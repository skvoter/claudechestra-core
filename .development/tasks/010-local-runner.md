# 010 — Local runner: executing plan steps safely

## Context

Phase 1 runner (`../specs/core.md` Runner, `../specs/safety.md` Execution): executes approved steps through skills, with a 30-minute timeout, at most one concurrent run, low priority (`nice`), refusing `destructive` steps. The spec calls the default a "subprocess-based local runner".

Depends on: 002 (models, `SkillContext`), 009 (path jail). The audit log and command helper are task 011; this task uses a minimal `RunLog` protocol that 011 implements, with an in-memory fake for tests.

## Reasoning

- **Run the plan in a child process** (`multiprocessing` with the `spawn` start method). That makes the timeout real (kill the child, which an in-process Python call can't guarantee), lets `os.nice` apply to the run only, and keeps the daemon alive if a skill crashes.
- One run at a time comes for free if the daemon calls `run()` synchronously; add a lock anyway so a misuse fails loudly.
- Validate everything before the first step: the skill exists and is enabled, inputs match its schema, risk isn't `destructive`. A plan that fails validation runs nothing.

## Implementation

### Files

```
src/claudechestra/runner/local.py
src/claudechestra/runner/context.py     # builds the SkillContext for a step
tests/runner/test_local.py
tests/fakes.py                          # FakeSkill(s), FakeRunLog; reused later
```

### `LocalRunner(registry, jail_factory, kb, timeout_s=1800, niceness=10)`

- `run(plan, ctx: RunContext) -> RunResult`:
  1. Pre-flight: resolve each step's skill from the registry (task 013 provides the real one; tests pass a dict); validate `inputs` with the skill's pydantic model; refuse `destructive` (step or skill).
  2. Create `output_dir`.
  3. Start a child process that runs the steps in order with a `SkillContext` (jailed files, module settings, KB, logger, command helper). Stop at the first failing step.
  4. Parent waits up to `timeout_s`; on timeout, terminate, then kill; result `failed` with "timeout after N min".
  5. Return `RunResult` with outputs, errors and log path.
- The child gets only what a skill may see: no vault path, no secrets, no config object.

### Tests to write first

- Two-step plan with a fake writing skill: both outputs exist; result `done`.
- `destructive` step refused before anything runs (no output dir created).
- Bad inputs refused in pre-flight.
- Skill raising an exception gives `failed` with the error; daemon process unaffected.
- Timeout: a fake skill that sleeps past a 1 s test timeout is killed; result `failed`.
- Child process runs with higher niceness (assert `os.getpriority` inside the fake skill's output).
- A skill trying to write outside the jail fails the step.

## Acceptance criteria

- Safety rules "allowlist", "refuse destructive", "timeout", "one run" and "nice" each have a named test.
- Fakes live in `tests/fakes.py` for reuse.
- `make check` passes; PR into `develop`.

## Out of scope

- Audit log contents and the external command helper (task 011). Loading skills from modules (task 013).

## Open questions

- Fake skills must be importable in a spawned child: define them in a real test module, not inside test functions.
- The kill switch can't interrupt a running run while the daemon blocks on it. Acceptable for MVP? (Recommend: yes; STOP prevents new runs. Note in `safety.md`.)
