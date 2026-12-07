# 011 — Command helper and audit log

## Context

`../specs/safety.md`: "every command, its args and exit code go to `Agent/Logs/<run_id>.md`". `../specs/core.md`: external tools (ffmpeg, rsync) are invoked "through a runner-provided helper so it is logged, timed out and niced"; modules must not import `subprocess` for user-facing work. Task 010 left a `RunLog` protocol and the `SkillContext.commands` slot for this.

## Reasoning

- One place that runs external tools means one place to enforce the timeout, the jail on file arguments, and logging.
- The audit log is a plain markdown note in the vault so the owner reads it on the phone next to the task.

## Implementation

### Files

```
src/claudechestra/runner/commands.py
src/claudechestra/runner/audit.py
tests/runner/test_commands.py
tests/runner/test_audit.py
```

### `CommandHelper(jail, log, deadline, which=shutil.which)`

- `run(tool: str, args: Sequence[str | Path], *, reads=(), writes=()) -> CommandResult`:
  - `tool` must be a bare name found on `PATH` (no shell, no `sh -c`, never `shell=True`).
  - `reads` are checked with `jail.check_read`, `writes` with `jail.check_new_file`, so the skill declares which arguments are files.
  - Runs with the remaining run time as timeout; captures exit code and a stdout/stderr tail (last ~50 lines).
  - Logs command, args, exit code, duration and output tail to the run log, then returns.
  - Refuses `sudo` and a small denylist (`rm`, `mv`, `dd`, `curl`, `wget`, `ssh`, `scp`) [Guess] as defence in depth.

### `RunLog` (markdown file at `Agent/Logs/<run_id>.md`)

- Header: task link, run id, start time, plan summary.
- Per step: skill, inputs, then each command as a fenced block with exit code and duration.
- Footer: result, outputs, errors, end time.
- Appends are flushed per entry so a crash still leaves a useful log.
- Exposes its vault-relative path for committing.

### Tests to write first

- A real harmless command (`/bin/echo` via name `echo`) is logged with args and exit code 0.
- A failing command (`false`) is logged with a non-zero exit code; the helper returns it, doesn't raise.
- File argument outside the jail refused before running.
- `sudo` and denylisted tools refused.
- A command exceeding the deadline is killed and logged as timed out.
- Log file contains header, steps and footer in order; partial log readable after a simulated crash.

## Acceptance criteria

- `safety.md` "Audit" rule has a named test. No `shell=True` anywhere in `src/` (test asserts it).
- `make check` passes; PR into `develop`.

## Out of scope

- Committing the log (poller, task 015).

## Open questions

- Should the log redact paths under the home folder (e.g. `~` instead of `/Users/<name>`) since the vault syncs to GitHub? Recommend yes [Guess].
