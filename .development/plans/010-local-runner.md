# Plan 010 — Local runner

## Summary

Add `LocalRunner`, the Phase 1 `Runner` (`specs/core.md` Runner, `specs/safety.md` Execution). It checks the whole plan before anything runs: every skill must exist and be enabled, every step's inputs must match the skill's schema, and no step may be `destructive`. Then it creates `output_dir` and runs the steps in order in a **spawned child process**. The child lowers its priority with `os.nice` and builds the path jail. Each step gets a `SkillContext` with jailed files, its module's settings, a KB that can write only under `KB/<module id>/`, a logger and a command slot. The child stops at the first failing step. The parent enforces the timeout (terminate, then kill) and allows only one run at a time. It returns a `RunResult`. The orchestrator calls the runner exactly as it calls `FakeRunner` today.

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-010` on branch `010-local-runner` (from `origin/develop`), because tasks 014, 016 and 019 run in parallel from the main checkout.

## Design decisions (beyond the task text)

1. **Only plain, picklable data crosses into the child.** The task's `jail_factory` would be a callable, and a lambda or closure cannot be pickled for the `spawn` start method. So the runner takes `read_roots: Sequence[Path]` and builds the `PathJail` inside the child. The child job is a frozen dataclass `_ChildJob` with: the steps (each with skill instance, module settings, validated inputs model and module id), `read_roots`, `output_dir`, `kb` and `niceness`. It carries no config object, no secrets and no vault path. One `PathJail` serves the whole run, so a folder made in step 1 accepts moves in step 2.
2. **The vault is never a read root, and the runner enforces it.** `LocalRunner` also takes `vault: Path`. The constructor raises `ValueError` if any read root equals the vault, is inside it, or contains it. The vault path stays in the parent; it is never put into `_ChildJob`. The config does not check this today. [Guess] The runner is the enforcement point because it is core safety code; a config validator could be added later.
3. **The child reports back over a one-way `multiprocessing.Pipe`.** It sends tagged tuples: `("step_started", i)`, `("log", text)`, `("step_done", i, SkillResult)`, `("step_failed", i, error)` and `("finished", kb_touched_paths)`. While it waits, the parent polls the pipe with the remaining time and writes each message to the run log. This has three effects:
   - The run log is written only in the parent, so the in-memory `FakeRunLog` works across processes.
   - On a timeout or a crash, the parent still knows which step was running.
   - The child's logic is a plain function, `_execute(job, send)`, that tests can also call in-process with a list as `send`. This covers it without subprocess coverage tricks.
4. **`ctx.log` is a per-run `logging.Logger` in the child.** A small `logging.Handler` sends each formatted record through the pipe as `("log", text)`.
5. **KB scoping lives in `runner/context.py` as `ScopedKnowledgeBase(kb, module_id)`.** `search` and `read` pass straight through, so skills read all of `KB/`. `write` refuses with `KBPathError` unless the first part of the path is `<module id>` and no part is `..`. The scope is not the whole of `KB/`: a path that is just `<module id>` is refused too. The module id is the skill-name prefix, which the loader already validates (`fake.echo` → `fake`).
6. **KB writes made in the child are reported to the parent.** The child writes to its own pickled copy of the KB. Its `touched_paths()` comes back in the `finished` message. `LocalRunner.touched_paths() -> list[str]` returns the accumulated, sorted, vault-relative paths, so the poller or composition root (015/017) can commit them. [Guess]
7. **`ctx.commands` is a placeholder until task 011.** `NoCommands.run(...)` raises `NotImplementedError("external commands arrive with task 011")`. That fails the step, and the run log records it. [Guess]
8. **`RunLog` Protocol, minimal, added to `interfaces.py`.** Task 011 implements it as a file.

   ```python
   class RunLog(Protocol):
       @property
       def path(self) -> str: ...  # vault-relative, e.g. "Agent/Logs/<run_id>.md"
       def begin(self, plan: Plan, ctx: RunContext) -> None: ...
       def step(self, index: int, step: Step) -> None: ...
       def line(self, text: str) -> None: ...  # skill log lines, errors, notes
       def finish(self, result: RunResult) -> None: ...
   ```

   The runner takes `run_log_factory: Callable[[RunContext], RunLog]`. Only the parent calls this factory, so it need not be picklable.
9. **Skill lookup goes through a Protocol that `SkillRegistry` satisfies**: `SkillLookup` with `get(name) -> Skill` and `settings_for(name) -> BaseModel`. Tests use the real `SkillRegistry` built from a `LoadReport`/`ModuleReport` holding fake skills. No new fake is needed.
10. **One run at a time**: a `threading.Lock` taken with `acquire(blocking=False)`. If a run is already in progress, the runner raises `RunnerBusyError`. The orchestrator already turns a runner exception into `failed`.
11. **Output dir**: created after pre-flight with `mkdir(parents=True, exist_ok=False)`. An existing dir fails the run before any step runs. Run ids are never reused, so an existing dir points to a bug. [Guess]
12. **Timeout handling**: on timeout, `terminate()`, then `join(5 s)`, then `kill()`. The error reads `"timeout after N min"`, with whole minutes; a timeout under 60 s (tests) reads `"timeout after N s"`. If the child exits without a `finished` message (a crash or `os._exit`), the run is `failed` with `"runner child exited with code X"`.

## Steps

1. **Fakes, tests first.** In `tests/fakes.py`, add module-level fake skills so a spawned child can import them:
   - `WriteFileSkill` (`fake.write`, writes `name`/`text` into the output dir)
   - `FailSkill` (raises)
   - `SleepSkill` (sleeps `seconds`)
   - `NiceProbeSkill` (writes `os.getpriority(PRIO_PROCESS, 0)` to a file)
   - `EscapeSkill` (tries to `write_new` to an absolute path outside the jail)
   - `KBWriteSkill` (writes a KB path given as input)
   - `ExitSkill` (`os._exit(3)`)
   - `DestructiveSkill` (risk `destructive`)
   - `LogSkill` (logs a line)

   Also add `FakeRunLog`, an in-memory list of entries, and a helper that builds a `SkillRegistry` with these skills under module `fake`.
2. **`ScopedKnowledgeBase` and `NoCommands`, tests first.** Write `tests/runner/test_context.py` with real `MarkdownKnowledgeBase` instances on `tmp_path`, then implement `runner/context.py`.
3. **`RunLog` and `SkillLookup` Protocols.** Add them to `interfaces.py` (`SkillLookup` could also sit in `runner/local.py`, see the open questions). Add a structural typing check that `SkillRegistry` satisfies `SkillLookup` and `FakeRunLog` satisfies `RunLog`.
4. **Pre-flight, tests first.** Unknown or disabled skill, bad inputs, `destructive` on the step or on the skill: each returns `failed` with a clear error. The output dir is not created, no child is started, and the run log has `begin`, the error and `finish`.
5. **In-process `_execute`, tests first.** Two steps run in order. Execution stops at the first failure. A jail violation fails the step. KB touched paths are reported. Log lines are forwarded. These tests call `_execute(job, send=list.append)` directly: fast and covered.
6. **Spawned child and parent loop, tests first.** These are the named safety tests below, using a real `spawn` child. Implement `LocalRunner.run`: the lock, pre-flight, mkdir, `Process(target=_child_main)`, the pipe loop with the deadline, then terminate or kill and build the result.
7. **Vault guard, tests first.** The constructor refuses a read root that equals the vault, is inside it, or contains it.
8. **Specs.** Edit `safety.md` and `core.md` (see below).
9. **Verify and ship.** Run `make check`, then coverage (`uv run pytest --cov=claudechestra.runner --cov-report=term-missing`), commit, push, and open a PR into `develop`.

## Files touched

New:
- `src/claudechestra/runner/local.py`:
  - `LocalRunner(*, skills: SkillLookup, read_roots: Sequence[Path], vault: Path, kb: KnowledgeBase, run_log_factory, timeout_s: float = 1800, niceness: int = 10)` with `run(plan, ctx) -> RunResult` and `touched_paths() -> list[str]`
  - `RunnerBusyError`
  - private `_ChildJob`, `_execute`, `_child_main`, `_PipeLogHandler`
- `src/claudechestra/runner/context.py`:
  - `StepContext`, a frozen dataclass implementing `SkillContext`
  - `ScopedKnowledgeBase`
  - `NoCommands`
  - `build_step_context(jail_files, settings, kb, module_id, log) -> StepContext`
- `tests/runner/test_local.py`
- `tests/runner/test_context.py`

Changed:
- `src/claudechestra/interfaces.py`: add `RunLog` and `SkillLookup` Protocols. Existing interfaces are unchanged; `Runner.run(plan, ctx)` stays as it is, so the orchestrator and `FakeRunner` are unaffected.
- `tests/fakes.py`: add the fake skills, `FakeRunLog` and the registry helper.

No new dependencies.

## Tests first

The tests use the real `SkillRegistry`, real `MarkdownKnowledgeBase` and `PathJail` on `tmp_path`, `FakeRunLog`, and no `unittest.mock`. They run offline, and no marker is needed (spawn needs only Python). Named safety tests in `tests/runner/test_local.py`:

- `test_safety_allowlist_unknown_or_disabled_skill_refused_before_run`: nothing is created.
- `test_safety_refuse_destructive_step_runs_nothing`: covers both step risk and skill risk; no output dir is created.
- `test_safety_timeout_kills_child_and_fails`: `SleepSkill(10 s)` with `timeout_s=1`. The result is `failed` with "timeout after 1 s", it returns in under ~7 s, and the child is not alive afterwards.
- `test_safety_one_run_at_a_time`: a run with `SleepSkill` goes in a thread. A second `run()` from the main thread raises `RunnerBusyError`. Then the first run finishes normally.
- `test_safety_nice_child_runs_at_lower_priority`: the probe value is ≥ the parent's priority + 10 (capped at 19), and the parent's priority is unchanged.
- `test_safety_jail_write_outside_fails_step`: `EscapeSkill` → `failed`, the error names the jail rule, and the outside file does not exist.
- `test_safety_vault_never_a_read_root`: the constructor raises for vault equal to, inside, or containing a read root.
- `test_safety_kb_writes_limited_to_module_folder`: an end-to-end run where `KB/fake/x.md` is written and `KB/other/x.md` fails the step.

Plus:
- A two-step plan with `WriteFileSkill`: both outputs exist, `done`, outputs listed in order, and `log_path` taken from the run log.
- Bad inputs are refused in pre-flight, with a pydantic error summary in `errors`.
- A skill that raises → `failed` with `"ValueError: boom"`; the next step does not run, and the test process is fine. A second run afterwards succeeds.
- `ExitSkill` → `failed` with "exited with code 3".
- An existing output dir → `failed` before running.
- `touched_paths()` reports `KB/fake/...` after a run.

`tests/runner/test_context.py`:
- The scoped KB allows writes under the module folder and refuses other modules, `..`, a bare module id and an absolute path. Read and search span all of `KB/`.
- `NoCommands.run` raises.
- `StepContext` exposes exactly settings, files, kb, log and commands.

## Spec updates (specs/ is outside git; listed in the PR description)

- `safety.md`, Execution, "Limits per run": the run executes in a spawned child process; the timeout kills it (terminate, then kill); one run at a time is enforced by a lock; `nice` applies to the child only; pre-flight refuses unknown or disabled skills, bad inputs and `destructive` before anything runs. The runner refuses a read root that overlaps the vault.
- `safety.md`, Control, "Kill switch": `STOP.md` prevents new runs but does not interrupt a run in progress (MVP).
- `core.md`, KnowledgeBase bullets: state that skill KB writes are limited to `KB/<module id>/`, enforced by the runner's `ScopedKnowledgeBase`. Mention `LocalRunner.touched_paths()` for committing KB writes made in the child.

## Risks and [Guess]es

- **Picklability.** Skill instances, settings models and inputs must pickle so they can be sent to a spawned child. Module skills are plain classes, so this should hold. If pickling fails, `Process.start()` raises before any step runs. The runner catches that and returns `failed` with "skill could not be sent to the run process". Fake skills live in `tests/fakes.py`, which the child can import because spawn copies `sys.path`.
- **Spawn start-up cost.** Each spawned run takes about 0.3–1 s, so `test_local.py` adds a few seconds. Most child logic is tested in-process through `_execute`.
- **The child's KB copy holds the vault path internally** (`MarkdownKnowledgeBase._root`). A skill that pokes at private attributes could find it. This is acceptable under the stated threat model (honest mistakes, not malicious modules); real sandboxing is in `[Later]`.
- **KB scoping is lexical.** A symlink created by the owner inside `KB/<module>/` and pointing into another module's folder would let writes through. The KB still refuses anything outside `KB/`.
- **Coverage of `_child_main`.** Code that runs only in the child is not measured by pytest-cov unless subprocess coverage is configured. `_child_main` is kept to a few lines (`os.nice`, then build the jail and logger, then `_execute`), and any uncovered lines will be explained in the PR.
- **Signals and the pipe**: a large `SkillResult` could fill the pipe. The parent reads continuously, so the child cannot block for long.
- [Guess] The `jail_factory` from the task text becomes `read_roots` (decision 1).
- [Guess] The runner, not the config, checks that the vault is not a read root (decision 2).
- [Guess] `touched_paths()` on the runner is how KB writes reach a commit (decision 6).
- [Guess] `NoCommands` stands in until 011 (decision 7).
- [Guess] The shape of the `RunLog` Protocol (decision 8). Task 011 may refine its method names; it should stay in parent-only use.
- [Guess] An existing output dir fails the run (decision 11).
- [Guess] The grace period between terminate and kill is 5 s, and the timeout message shows seconds when the timeout is under 60 s.

## Review decisions (owner, approved)

1. `STOP.md` does not interrupt a run in progress (MVP); noted in `safety.md`.
2. KB writes reach the commit through `LocalRunner.touched_paths()`; `RunResult` is unchanged.
3. The vault-overlap check stays in the runner constructor; task 016's `doctor` reports it too. No `CoreConfig` validator.
4. `RunLog` and `SkillLookup` Protocols go in `interfaces.py`.
5. **Addition**: pre-flight refuses a step whose stated risk differs from its skill's declared risk in either direction. The run fails before anything starts; the log names the step and both risks. Named test: `test_safety_step_risk_must_match_skill_risk`.

All [Guess] items above are accepted, including `read_roots` instead of `jail_factory`.

## Open questions

1. **Kill switch during a run**: is it acceptable for MVP that `STOP.md` does not interrupt a run in progress (recommended: yes, and note it in `safety.md`)?
2. **KB commit path**: is `LocalRunner.touched_paths()` acceptable for KB writes made in the child? The alternative is to add a `kb_touched` field to `RunResult`, which changes a shared model.
3. **Vault check location**: is the runner constructor the right place to check that the vault is not a read root? A `CoreConfig` validator would also report it at `doctor`/startup. Both could be done, but the config change is outside this task.
4. **`RunLog` and `SkillLookup`**: `interfaces.py` (proposed) or `runner/`?
5. **Step risk vs skill risk**: if a step claims `read` but its skill is `write`, should that be refused as a plan mismatch? The proposal refuses only `destructive` (on either), as the task says.

## Implementation notes

- `build_step_context` was not needed: `_execute` constructs `StepContext` directly (KISS).
- `LocalRunner` types `kb` as `TrackedKnowledgeBase` (a `KnowledgeBase` with `touched_paths()`, satisfied by `MarkdownKnowledgeBase`), defined in `runner/local.py`, so the child can report KB writes.
- Messages from the child are small frozen dataclasses (`StepStarted`, `LogLine`, `StepDone`, `StepFailed`, `Finished`) instead of tagged tuples, so mypy checks them.
