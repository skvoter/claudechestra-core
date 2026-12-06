# Plan 018: Phase 1 end-to-end lifecycle test

## Summary

Prove the Phase 1 "done when" (`../specs/roadmap.md`, `../specs/core.md` Testing expectations):
a task note in a test vault goes `new -> planned -> approved -> running -> done` through the real
composition root (`build_daemon`), real git (bare remote + "mac" + "phone" clones), the real
`LocalRunner` child process and the real `CommandHelper`, with only the planner stubbed
(`RunDeps.planner = FakePlanner`). Six scenarios live in `tests/e2e/test_lifecycle.py` and run in
`make test`, offline, skipping if `git` is missing. The test becomes core's regression test until
`claudechestra-testing` exists (Phase 2).

Worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-018`, branch
`018-phase1-end-to-end-test`, from `origin/develop` (all core tasks merged, 017 included).

## What the code already gives (read before planning)

- `tests/conftest.py` already holds the one `vaults` fixture (bare `remote.git` with `main`, seeded
  with `Agent/Tasks/.gitkeep`, `KB/notes.md`, `README.md`; clones `mac` and `phone`; git config
  isolated via `GIT_CONFIG_GLOBAL=/dev/null`). `tests/gitrepo.py` has `git`, `write`,
  `owner_commit`, `Vaults`. `tests/vault/*` and `tests/test_daemon.py`, `tests/test_cli.py`,
  `tests/test_doctor.py` all use these; `tests/vault/fixtures/` holds only static note texts.
- `tests/test_daemon.py` has `FAKE`, `KEY`, `NOTE`, `echo_plan`, `which_from`, `make_config`,
  `make_deps`, `phone_push`, `phone_read` and the 017 happy-path test
  `test_daemon_plans_runs_and_commits_logs_and_kb_notes`. `tests/test_cli.py` imports `KEY`,
  `NOTE`, `make_deps` from `tests.test_daemon`, and `needs_git`, `write_config` from
  `tests.test_doctor`; it also defines the `run_logging` fixture. `needs_git` and `which_from`
  are defined twice (test_daemon, test_doctor).
- `RunDeps` (frozen dataclass): `clock: Callable[[], datetime]`, `planner: Planner | None`,
  `log_file`, `home`, `secrets`, `entry_points`, `env`, `which`. `build_daemon` passes `clock` to
  the store, committer, orchestrator (run ids too) and poller.
- `MarkdownTaskStore.archive(now)` moves `done/failed/rejected` notes whose **file mtime** is older
  than `clock() - 7 days`. Mtime is real time, so a fake clock must start at real "now" and then
  advance; +8 days is then safely past the cutoff.
- `Echo` (`tests/fake_module/skills.py`) writes `echo.txt` in the output dir and `KB/fake/echo.md`.
  **It runs no command** through `ctx.commands`, so today no run log contains a command.
- `LocalRunner._preflight` refuses a step if `"destructive" in (step.risk, skill.risk)`, before
  the output dir is created; the run log (`Agent/Logs/<run_id>.md`) is still written as the audit.
- `VaultSync.commit(paths, message, kb_paths=...)` accepts `paths` only under `Agent/` and
  `kb_paths` only as `KB/<module id>/...md`; author is `agent <agent@claudechestra.local>`.
- `claudechestra run --once` (cli.py) reads `ctx.obj` as `RunDeps`, loads the config file from
  `deps.config_path`, configures logging to `deps.resolved_log_file()`, builds the daemon, calls
  `startup()` and one `run_cycle()`. Each invocation is a new process-level daemon (new
  orchestrator memory), unlike the launchd loop.
- Measured: the 017 happy path takes ~0.9 s call + ~0.25 s setup; the full suite ~56 s.

## Decisions on the review points

1. **Overlap with the 017 test.** Scenario 1 is a strict superset of
   `test_daemon_plans_runs_and_commits_logs_and_kb_notes`, so that test **moves** to
   `tests/e2e/test_lifecycle.py` as scenario 1 and is deleted from `test_daemon.py`.
   `test_daemon.py` keeps the composition-root and loop tests (crash recovery, build errors,
   stale rebase, `run_forever`, logging, signals). No fixture is duplicated: the `vaults` fixture
   stays the single one in `tests/conftest.py` (it already serves `tests/vault/`); the e2e conftest
   only adds an e2e harness fixture on top of it. Helpers used by three files (test_daemon,
   test_cli, e2e) move out of test modules into one helper module, `tests/rundeps.py` (rule of
   three); `phone_push`/`phone_read`/`phone_remove`/`needs_git` go to `tests/gitrepo.py`; the
   `run_logging` fixture moves from `test_cli.py` to `tests/conftest.py`.
2. **Scenario 6 rule.** The real rule (task-lifecycle.md "agent commits only files under
   `Agent/` ... and the KB notes skills wrote under `KB/<module id>/`") is asserted, not
   "only `Agent/`": every commit authored by `agent` on the remote touches only paths under
   `Agent/` or `KB/<id>/` for a module id that took part in that test's runs (here only `fake`,
   because `Echo` writes `KB/fake/echo.md`). Scenario 1 asserts `KB/fake/echo.md` is in such a
   commit, so the KB half of the rule is exercised, not vacuous.
3. **Destructive skill.** Least invasive: a **second fake module** `tests/fake_module_ops/`
   (module id `ops`), leaving `tests/fake_module/` and its three loader tests untouched. It holds
   both new skills: `ops.say` (runs `echo` through `CommandHelper`, see 5) and `ops.wipe`
   (`risk = "destructive"`). The e2e config enables `["fake", "ops"]`. Updating the three loader
   assertions was the alternative; rejected because `fake.echo` is the loader's "minimal valid
   module" and the extra skills would leak into every test that lists enabled skills.
4. **Clock.** `FakeClock` in `tests/fakes.py`: a callable starting at real
   `datetime.now().astimezone()` (because archive compares against real file mtimes) with
   `advance(timedelta)`. Passed as `RunDeps.clock`; no `time`/`datetime` patching.
5. **Command in the run log.** `Echo` runs no command, so scenario 1's plan has two steps:
   `fake.echo {"text": "hello"}` then `ops.say {"text": "hello"}`, which calls
   `ctx.commands.run("echo", ["hello"])`. `echo` is a real binary on `PATH` (`/bin/echo` on macOS,
   `/usr/bin/echo` on Linux), not denylisted, takes no path argument, and writes nothing. The test
   asserts the run log contains `$ echo hello` and `exit 0`. This also proves a multi-module plan.
6. **Driver.** Recommend `Daemon.run_cycle()` on one `build_daemon` daemon per test: it matches
   the launchd loop (one long-lived orchestrator), returns a `CycleReport` to assert on, and is
   faster. The CLI path is covered by running **scenario 1 twice**, parametrized over a `driver`
   (`"daemon"`, `"cli"`); the CLI driver calls `CliRunner().invoke(app, ["run", "--once"],
   obj=deps)` and asserts exit code 0. Scenario 1's assertions read vault state only, so they
   hold for both drivers.
7. **Offline, fast, isolated.** All tests carry `needs_git`. Nothing touches the network (local
   bare remote), the Keychain (`FakeSecretStore`, and the planner is injected so
   `make_claude_planner` is never called), `~/Library` (`RunDeps.home = tmp_path`,
   `log_file = tmp_path/logs/core.log`) or `launchctl` (`run --once` never touches launchd).
   Git user config is isolated by the existing `vaults` fixture. Expected runtime: about
   1-1.5 s per scenario that spawns a run (1 x2, 5) and 0.4-0.8 s for the others, so **~5-7 s
   total**, suite ~56 s -> ~61 s (minus the moved 017 test, ~1 s).
8. **Specs** (`../specs` is not a git repo; edited on disk, listed in the PR):
   - `roadmap.md` Phase 1: add `- **Status:** done. Proven by core `tests/e2e/test_lifecycle.py`
     (task 018).`
   - `testing.md` line 11: "Vault git sync: pull, commit only under `Agent/`, push, conflicts" ->
     "commit only under `Agent/` plus skills' notes under `KB/<module id>/`"; line 26: name the
     location (`claudechestra-core/tests/e2e/`).
   - `core.md` Testing expectations: one line pointing at `tests/e2e/test_lifecycle.py` and the
     scenarios it covers.
   - **Obsidian core roadmap checklist: not edited.** For the owner: the Phase 1 item
     "end-to-end test (new -> done with fake module)" should be ticked and Phase 1 marked done,
     referencing core PR for 018; Phase 1b (monitoring) becomes the next open item.

## Steps

Each step: write/move the test, run it, see it fail (or, for pure moves, pass unchanged), then
implement.

1. **Refactor shared test helpers (no behaviour change).**
   - New `tests/rundeps.py`: `FAKE`, `OPS` entry points, `KEY`, `NOTE`, `echo_plan`,
     `which_from`, `make_config`, `make_deps` (moved from `test_daemon.py`; `which_from` replaces
     the copy in `test_doctor.py`).
   - `tests/gitrepo.py`: add `needs_git`, `phone_push`, `phone_read` (moved from test_daemon) and
     `phone_remove(vaults, rel, message)` (`git rm` + commit + push; for scenario 4).
   - `tests/conftest.py`: add the `run_logging` fixture (moved from `test_cli.py`).
   - Update imports in `test_daemon.py`, `test_cli.py`, `test_doctor.py`.
   - Run `make test`: same count, all green.
2. **`FakeClock`** in `tests/fakes.py` (`__call__`, `advance`). Covered through scenario 3; no
   separate test (trivial fake).
3. **Second fake module `tests/fake_module_ops/`** (`__init__.py` with `ModuleRef`,
   `claudechestra.toml` with id `ops`, version `0.1.0`, `core = ">=0.1,<0.2"`, no system
   requirements, two `[[skills]]`; `skills.py` with `Say` and `Wipe`).
   - Test first: a small loader test in
     `tests/modules/test_loader.py`, `test_ops_fake_module_loads_enabled`: both skills load,
     `ops.wipe` keeps risk `destructive`, module `enabled`. Fails (package missing), then add it.
4. **E2E harness** `tests/e2e/__init__.py`, `tests/e2e/conftest.py`:
   - `e2e` fixture builds a small `Lifecycle` dataclass: `vaults`, `clock: FakeClock`,
     `planner: FakePlanner` (its `make` dispatches on the task title: "Echo" -> two-step plan,
     "Wipe" -> one `ops.wipe` step with `risk="destructive"`), `output_root`, `deps`
     (`make_deps` with `entry_points=[FAKE, OPS]`, the clock, the planner, config written to
     `tmp_path/config.toml` via `write_config(..., enabled='["fake", "ops"]')`), and a lazily
     built `daemon`. Before any test push it runs
     `git -C remote config core.logAllRefUpdates true` so the bare remote keeps a reflog.
   - Helpers in the test module: `cycle(e2e, driver)`, `status(text)`, `field(text, name)`
     (via `vault.note.parse_note`), `assert_agent_commits_clean(vaults, kb_modules={"fake"})`,
     `assert_no_force_push(remote)`.
5. **Scenarios** in `tests/e2e/test_lifecycle.py`, each written and run red first (red here means
   the harness/scenario assertion fails until the helper or module exists; core code is not
   expected to change). Every test ends with `assert_agent_commits_clean` and
   `assert_no_force_push` (scenario 6).
   1. `test_happy_path[daemon|cli]`: phone pushes `Agent/Inbox/t.md` (`status: new`, title
      "Echo") -> cycle -> phone pulls: `Agent/Inbox/t.md` gone, `Agent/Tasks/t.md` has
      `## Plan` with the plan block, `status: planned`, `plan_sha` and `run_id` set -> phone sets
      `approved`, pushes -> cycle -> phone pulls: `status: done`; `## Result` lists
      `<output_root>/<run_id>/echo.txt`, which exists with `hello`; `Agent/Logs/<run_id>.md`
      exists and contains `$ echo hello` and `exit 0`; `KB/fake/echo.md` is `hello\n`. Lifecycle
      on the remote: walking `git rev-list --reverse main` and reading the note's `status` at
      the Inbox or Tasks path gives exactly `new, planned, approved, running, done` (the
      `running` comes from the checkpoint commit pushed before the run).
   2. `test_edited_plan_is_not_run`: after planned, phone changes the visible summary in the
      plan block ("Echo hello." -> "Echo bye.") and sets `approved` -> cycle -> `status:
      planned`, `## Result` contains `MISMATCH_MESSAGE`, no `<output_root>/<run_id>`, no
      `Agent/Logs/<run_id>.md`, planner called once.
   3. `test_rejected_is_not_run_and_archived_after_8_days`: after planned, phone sets `rejected`
      -> cycle -> still in `Agent/Tasks/`, no output, no run log, `report.archived == ()` ->
      `clock.advance(timedelta(days=8))` -> cycle -> phone pulls: `Agent/Archive/t.md` exists,
      `Agent/Tasks/t.md` gone.
   4. `test_kill_switch_pauses_and_resumes`: phone pushes `Agent/STOP.md` and a new inbox note
      -> cycle -> `report.paused`, planner not called, note still in `Agent/Inbox/` on the phone,
      remote `main` unchanged -> `phone_remove(STOP.md)` -> cycle -> not paused, note planned.
   5. `test_destructive_skill_fails_preflight`: note titled "Wipe" -> planned -> approved ->
      cycle -> `status: failed`, `## Result` contains `destructive steps are refused`,
      `<output_root>/<run_id>` does not exist, no `KB/` change, run log lists the refusal.
   6. **Agent commits** (in every test via the helpers): every commit on the remote authored
      `agent` touches only `Agent/**` or `KB/fake/**`; every other commit is authored `owner`
      (phone/seed); the remote reflog of `refs/heads/main` is non-empty and each entry is a
      descendant of the previous one (`git merge-base --is-ancestor old new`), so no force push.
6. **Specs** on disk (point 8).
7. `make format`, `make check`, coverage (`uv run pytest --cov=claudechestra
   --cov-report=term-missing`): core code is unchanged, so coverage must not drop after the 017
   test moves.
8. Push, PR into `develop`, listing the spec edits made outside git and the Obsidian item.

## Files touched

New:
- `tests/e2e/__init__.py`, `tests/e2e/conftest.py`, `tests/e2e/test_lifecycle.py`
- `tests/fake_module_ops/__init__.py`, `claudechestra.toml`, `skills.py`
  (`Say`: `name = "ops.say"`, `risk = "read"`, inputs `{text: str}`, preview
  `commands=[f"echo {text}"]`; `Wipe`: `name = "ops.wipe"`, `risk = "destructive"`, no inputs,
  `run` returns a message and never runs in tests)
- `tests/rundeps.py`

Changed (tests only; no `src/` change expected):
- `tests/test_daemon.py` (017 happy path moved out; helpers imported from `tests/rundeps.py`)
- `tests/test_cli.py`, `tests/test_doctor.py` (imports; `run_logging` and `which_from` moved)
- `tests/conftest.py` (`run_logging`), `tests/gitrepo.py` (`needs_git`, `phone_*`),
  `tests/fakes.py` (`FakeClock`), `tests/modules/test_loader.py` (one new test)

Specs (outside git): `../specs/roadmap.md`, `../specs/testing.md`, `../specs/core.md`.

## Risks

- **Spawn cost**: each real run spawns a child Python (~0.5 s). Three runs in total (scenario 1
  x2, scenario 5 has no spawn because preflight fails first). Acceptable.
- **mtime vs fake clock**: archive compares the fake clock with real mtimes; starting the clock
  at real now and advancing 8 days keeps a 1-day margin. Documented in `FakeClock`.
- **`echo` on PATH**: present on every macOS/Linux; the child resolves it with `shutil.which`
  and the test process `PATH`. If missing the run fails loudly, not flakily.
- **Bare remote reflog**: off by default for bare repos; the e2e fixture turns it on before the
  first test push. If an implementation detail of git keeps it empty, the helper asserts
  non-empty so the check cannot pass vacuously.
- **CLI driver and in-process logging**: `run --once` adds handlers to the `claudechestra`
  logger; the moved `run_logging` fixture removes them.
- If any scenario exposes a core bug, stop and update this plan (bug fix tests-first, separate
  step) instead of patching silently.

## [Guess]es

- [Guess] Second fake module `ops` with `ops.say` and `ops.wipe` instead of growing
  `tests/fake_module/`.
- [Guess] "Nothing written" for scenario 5 means no output dir and no KB change; the run log
  under `Agent/Logs/` is still written, because it is the audit trail (safety.md "nothing
  created" read as nothing outside the audit).
- [Guess] "No force push" proven by reflog ancestry on the bare remote (with
  `core.logAllRefUpdates` turned on by the test).
- [Guess] Scenario 1 also asserts the full status sequence from the remote history, including
  `running` from the checkpoint commit.

## Open questions for the reviewer

1. OK to move the 017 happy-path test out of `test_daemon.py` (not keep both)?
2. OK to extract `tests/rundeps.py` and dedupe `needs_git`/`which_from` in the same PR, or keep
   the refactor minimal (only what e2e needs) and leave `test_doctor.py` alone?
3. Should the e2e tests also carry a marker (e.g. `e2e`) so they can be selected, while still
   running in plain `make test`?
4. Obsidian core roadmap checklist: the exact item name is unknown to me; please confirm it with
   the owner.
