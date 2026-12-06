# Plan 011 — Command helper and audit log

## Summary

Two pieces of core safety code, both in `runner/`:

- `CommandHelper` (`runner/commands.py`) replaces the `NoCommands` placeholder in `SkillContext.commands`. It is the only way a skill runs an external tool (ffmpeg, rsync). Rules: the tool is a bare name found on `PATH`, it is never run through a shell, and a denylist is refused. File arguments are declared as `reads`/`writes` and checked by the run's `PathJail`. The tool runs with the remaining run time as its timeout. The helper captures the exit code and the last 50 output lines, logs every command, and returns a `CommandResult`. A failing or timed-out command is returned, not raised.
- `MarkdownRunLog` (`runner/audit.py`) implements the `RunLog` Protocol from 010 as a markdown note at `Agent/Logs/<run_id>.md` in the vault. It has a header, one section per step, each command as a fenced block, and a result footer. Every entry is appended and flushed on its own, so a crash still leaves a readable log. `RunLog.path` gives the vault-relative path that 015 commits.

The work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-011` on branch `011-command-helper-and-audit-log`, branched from `origin/develop`. Task 015 runs in parallel from the main checkout.

## Design decisions (beyond the task text)

1. **The helper runs in the child, and the log is written in the parent.** That is 010's design, and this task keeps it. The `CommandHelper` is built inside the spawned child, next to the `JailedFiles`, and both share the run's single `PathJail`. Nothing new has to be pickled: `_ChildJob` gains only `timeout_s: float`. The helper logs through a small `CommandLog` Protocol (`command(record)`, `line(text)`). In the child, `_SendCommandLog(send)` implements that Protocol by sending messages to the parent: a new `CommandRan(record)` message for a command, and the existing `LogLine` for a refusal. The parent passes each message on to `RunLog`. If the child is killed, every command it finished is already in the log.
2. **The `RunLog` Protocol gains `command(record: CommandRecord) -> None`.** This changes the 010 interface. A command entry is structured data (argv, exit code, duration, timed out, output tail). The parent's `RunLog` turns it into a fenced block, so all markdown formatting lives in `audit.py`. The alternative was to format the block in the child and send it as a `LogLine`. That would split the log format across two files and turn the block into a bullet line. `RunLog` then structurally satisfies `CommandLog` too, so in-process tests can hand a real `MarkdownRunLog` or `FakeRunLog` straight to the helper.
3. **`CommandRecord` is a new frozen model in `models.py`.** Fields: `tool`, `argv: list[str]` (args as passed, paths stringified), `exit_code: int`, `duration_s: float`, `timed_out: bool`, `output_tail: str`. It sits in `models.py` because `interfaces.py` needs it and it must pickle across the pipe. Pydantic models pickle fine.
4. **Deadline.** The child computes its own command deadline at start: `time.monotonic() + timeout_s - _COMMAND_GRACE_S` (2 s). The two processes do not share a monotonic reference, and the child starts slightly after the parent, so the helper always times out a tool before the parent kills the child. Each `run` call gets `timeout = deadline - now`. If no time is left, the tool is not started; the helper logs the command as timed out and returns `CommandResult(exit_code=-1, timed_out=True, ...)`. The helper takes a `clock` argument (default `time.monotonic`) for tests.
5. **Process handling.**
   - The tool starts with `subprocess.Popen([resolved_path, *args], shell=False, stdin=DEVNULL, stdout=PIPE, stderr=STDOUT, cwd=output_dir, start_new_session=True)`.
   - A reader thread keeps the last 50 lines in a `deque(maxlen=50)`, decoded with `errors="replace"`. Lines longer than 1000 characters are cut, because ffmpeg's `\r` progress output can form one very long line.
   - On timeout, `os.killpg` sends SIGTERM, waits 5 s, then sends SIGKILL, so the tool's own children die too.
   - `exit_code` is the return code, which is negative for a signal.
6. **Orphan guard.** The parent can still kill the child while a tool runs: a skill can do pure-Python work past the grace window and then start a tool. `_child_main` therefore installs a SIGTERM handler that kills the active tool's process group and then exits. `CommandHelper.kill_active()` is a small public method; tests call it directly on a running `sleep`.
7. **Tool resolution and refusals.** Every refusal is logged as a line, then raised as `CommandRefusedError(PermissionError)`. The exception fails the step unless the skill catches it. The rules:
   - `tool` must be a non-empty bare name: no `/`, no whitespace.
   - It is resolved with the injected `which` (default `shutil.which`); a missing tool is refused.
   - The denylist is checked on both the given name and the basename of the `realpath` of the resolved path, case-folded. macOS filesystems are case-insensitive, so `RM` finds `rm`, and a symlink alias can point at a denied tool. The denylist is `sudo su doas rm mv dd curl wget ssh scp` (task) plus the shells and launchers `sh bash zsh dash ksh fish csh tcsh env xargs osascript` [Guess]. The task says "no `sh -c`", and `env`, `xargs` and `osascript` re-open that door.
   - File arguments: each `reads` entry goes through `jail.check_read` and each `writes` entry through `jail.check_new_file`, all before anything starts. [Guess] Every `Path` instance in `args` must also be listed in `reads` or `writes`, otherwise the command is refused. The task leaves this to the skill, but this catches the obvious mistake of passing a `Path` without declaring it. A `str` arg is not checked, which covers flags like `-i` and ffmpeg filters.
8. **Environment for the tool** [Guess]. The tool gets a minimal environment: `PATH`, `HOME`, `LANG`, `LC_ALL`, `TMPDIR`, copied from the child's own environment when set. Nothing else is inherited, so stray tokens in the daemon's env never reach a tool. Its working directory is the output dir.
9. **Log file format** (`MarkdownRunLog`):
   ````markdown
   # Run 20261205-2110-a3f9

   - Task: [[Agent/Tasks/master.md]]
   - Started: 2026-12-05 21:10:03
   - Plan: Master the track

   ## Step 1: audio.master_track

   Inputs: `{"src": "~/Music/a.wav"}`

   - <skill log line>

   ```text
   $ ffmpeg -i ~/Music/a.wav ~/AgentOutput/20261205-2110-a3f9/a.wav
   ```
   exit 0 · 3.2 s

   ```text
   <output tail, if any>
   ```

   ## Result

   - Status: done
   - Outputs: …
   - Errors: …
   - Ended: 2026-12-05 21:13:40
   ````
   - The task link is a wiki link, like `plan_render`'s `Log: [[...]]`.
   - Argv parts are quoted with `shlex.join` for display only.
   - The fence for a block is longer than the longest run of backticks in its content, so tool output can't break the note.
   - Multi-line `line()` text is indented under its bullet.
   - A timed-out command reads `timed out after N s`.
   - Times come from an injected `now` (default `datetime.now`, local time).
10. **Writing the file.**
    - `begin` creates the file exclusively (`O_EXCL`). Run ids are never reused, so an existing log means a bug and raises. `begin` also creates `Agent/Logs/` if it is missing.
    - Every later call opens the file in append mode, writes one entry and closes it, which flushes. [Guess] No `fsync`: a crash of our process does not lose data the OS already holds, and a power loss is out of scope.
    - A call before `begin` raises `RuntimeError`.
    - `run_id` must match `^[0-9A-Za-z_-]+$`, checked in the constructor, so a bad id can't place the log outside `Agent/Logs/`.
    - Signature: `MarkdownRunLog(vault: Path, ctx: RunContext, *, now=datetime.now, home=Path.home())`. The composition root (017) passes `functools.partial(MarkdownRunLog, vault)` as `run_log_factory`. The log is built only in the parent, so it need not pickle.
11. **Home-folder redaction** (open question in the task; implemented as recommended) [Guess]. Every string `MarkdownRunLog` writes has `str(home)` replaced by `~` when it appears as a path prefix (followed by `/`, whitespace, a quote or end of string). Because the rewrite happens in one place in the parent, inputs, argv, errors, outputs and output tails are all covered. `RunResult` and the task note are not affected (plan_render is not touched).
12. **`NoCommands` is removed**, along with its test. `StepContext` is unchanged.
13. **Fakes.**
    - `FakeRunLog` gets `command(record)`, which records `"$ <tool> <args> -> <exit>"`. `FakeRunLogs` is kept: orchestrator and runner tests still use the in-memory log.
    - New picklable fake skills in `tests/fakes.py`:
      - `CommandSkill` (`fake.command`) runs `inputs.tool` with `inputs.args`, declaring any `reads`/`writes`, and returns the `CommandResult` in its message.
      - `CommandRefusedSkill` tries `sudo`.

## Steps

1. **`CommandRecord` model and `RunLog.command`, tests first.**
   - `tests/test_models.py`: the model is frozen, rejects extra fields and round-trips through `pickle`.
   - `tests/test_interfaces.py`: `FakeRunLog` satisfies `RunLog`, and `RunLog` satisfies `CommandLog`, checked with mypy-visible assignments as existing tests do.
   - Add the model, the Protocol method and `FakeRunLog.command`.
2. **`CommandHelper`, tests first** (`tests/runner/test_commands.py`). Real `PathJail` on `tmp_path`, real `echo`/`false`/`sleep`; the log is `FakeRunLog`.
   - `test_echo_is_logged_with_args_and_exit_code_0`: returns exit 0, the tail contains the output, and the log has `$ echo hello` with exit 0.
   - `test_failing_command_returns_nonzero_and_is_logged`: `false` gives a non-zero exit, nothing is raised, and it is logged.
   - `test_read_outside_jail_refused_before_running`: `reads=[/etc/hosts]` raises `JailPolicyError`. A `writes` entry pointing at a marker file shows nothing ran (the marker is never created), and no command record is logged.
   - `test_write_over_existing_file_refused`: a `writes` entry on an existing file is refused.
   - `test_undeclared_path_arg_refused` [Guess, decision 7].
   - `test_sudo_and_denylist_refused` (parametrised over the denylist, plus `RM` and a symlink named `harmless` pointing at `rm` placed in a fake `which` dir). Each is refused and logged as a refusal line.
   - `test_tool_must_be_bare_name` (`/bin/echo`, `echo x`, `""`) and `test_unknown_tool_refused` (`which` returns `None`).
   - `test_command_past_deadline_is_killed_and_logged_timed_out`: `sleep 30` with a 0.5 s budget comes back `timed_out=True` in under ~6 s, and the log reads "timed out".
   - `test_no_time_left_does_not_start`: the injected clock is past the deadline.
   - `test_timeout_kills_process_group`: `sleep` started under a fake tool. The fake `which` resolves `wrapper` to a test script that spawns `sleep 300 &` and waits. The test reads the grandchild's pid from a file in `tmp_path` and checks that it is gone.
   - `test_kill_active_stops_running_tool`: run in a thread, then call `kill_active()`.
   - `test_output_tail_keeps_last_50_lines` (`seq 1 200` gives lines 151–200) and `test_long_line_is_cut`.
   - `test_minimal_environment`: `env` is denied, so `printenv` is used. A variable set in the test's env is absent, and `PATH` is present.
   - `test_cwd_is_output_dir` (`pwd`).
3. **`MarkdownRunLog`, tests first** (`tests/runner/test_audit.py`). Real files on `tmp_path`, fixed `now`, fake `home`.
   - `test_path_is_agent_logs_run_id`.
   - `test_header_steps_commands_footer_in_order`: the whole note, compared as text.
   - `test_partial_log_readable_after_crash`: `begin`, `step`, `command` and `line` without `finish`, then a fresh read of the file shows all four.
   - `test_audit_every_command_args_and_exit_code_in_log` (the named test for safety.md "Audit"): a real `CommandHelper` writes into a real `MarkdownRunLog`. Both `echo` and `false` appear with their args and exit codes.
   - `test_home_paths_redacted`.
   - `test_backticks_in_output_do_not_break_fence`.
   - `test_existing_log_refused`, `test_bad_run_id_refused`, `test_write_before_begin_raises`.
4. **Wire into `LocalRunner`, tests first** (`tests/runner/test_local.py`).
   - In-process `_execute` with `CommandSkill`: messages include `CommandRan` with the record.
   - Spawned run with a real `MarkdownRunLog`: the log file contains the `echo` command block under step 1 and the result footer. `RunResult.log_path` is `Agent/Logs/<run_id>.md`.
   - `CommandRefusedSkill` fails the step, and the refusal is in the log.
   - Implementation:
     - `_ChildJob.timeout_s`.
     - `_execute` keeps the jail in a variable and builds the `CommandHelper` once per run.
     - The `CommandRan` message and its parent `match` arm call `log.command(record)`.
     - `_child_main` installs the SIGTERM handler.
     - `NoCommands` and its test are removed.
5. **No `shell=True` anywhere**, test first. `tests/test_no_shell.py` walks the AST of every file under `src/` and fails on a `shell=` keyword that is not the constant `False`, and on any call to `os.system`, `os.popen` or `os.exec*`/`os.spawn*`.
6. **Specs** (small targeted edits, re-read right before editing):
   - `safety.md` "Audit": the rule as enforced, covering the helper rules, the denylist, the log format summary, home redaction and the named test.
   - `core.md` `SkillContext` paragraph: the `commands` rules and `CommandRefusedError`. Interfaces: `RunLog.command` and `CommandRecord`.
   - `task-lifecycle.md`: the log note format in one line, next to the `Agent/Logs/<run_id>.md` [Guess] line.
7. **Verify**: run `make format` (it also formats this plan's code blocks), then `make check`, then coverage on `claudechestra.runner` and `claudechestra.models`. Commit in small commits, push with `git push -u origin 011-command-helper-and-audit-log`, and open a PR into `develop` that lists the spec edits and `[Guess]`es.

## Files touched

New:
- `src/claudechestra/runner/commands.py`:
  - `CommandHelper(jail: PathJail, log: CommandLog, deadline: float, *, which=shutil.which, clock=time.monotonic, env=os.environ)`, with `.run(...)` (implements `Commands`) and `.kill_active()`
  - `CommandLog` Protocol
  - `CommandRefusedError`
  - `DENYLIST`
  - `TAIL_LINES = 50`
- `src/claudechestra/runner/audit.py`: `MarkdownRunLog`, implementing `RunLog`, plus private formatting and redaction helpers.
- `tests/runner/test_commands.py`, `tests/runner/test_audit.py`, `tests/test_no_shell.py`.

Changed:
- `src/claudechestra/models.py`: adds `CommandRecord`.
- `src/claudechestra/interfaces.py`: `RunLog.command(record)`.
- `src/claudechestra/runner/local.py`:
  - `CommandRan` message, `_SendCommandLog`
  - `_ChildJob.timeout_s`, `_COMMAND_GRACE_S`
  - helper wiring, SIGTERM handler
- `src/claudechestra/runner/context.py`: `NoCommands` removed.
- `tests/fakes.py`: `FakeRunLog.command`, `CommandSkill`, `CommandRefusedSkill`.
- `tests/runner/test_context.py`, `tests/runner/test_local.py`, `tests/test_models.py`, `tests/test_interfaces.py`.
- Specs: `safety.md`, `core.md`, `task-lifecycle.md` (outside the repo, listed in the PR).

No new dependencies. Tests use `echo`, `false`, `sleep`, `seq`, `printenv`, `pwd` and `sh` (as a test fixture script only, never through the helper's name check). All of these ship with macOS and Linux, so no marker is needed, like the existing git tests.

## Risks

- **Orphaned tools** if the child is killed with SIGKILL (the parent escalates after 5 s). The tool keeps running in its own session. Mitigation: the grace window plus the SIGTERM handler. A SIGKILL is only sent when the handler itself hangs.
- **`PATH` under launchd** is minimal (`/usr/bin:/bin:/usr/sbin:/sbin`), so Homebrew's ffmpeg won't be found. That belongs to the plist (017) or `doctor`, but it surfaces here as "tool not found". It is noted in the PR.
- **Timing-based tests** (timeouts, kill) could be flaky on a loaded CI. They use generous upper bounds and short budgets.
- **Changing the `RunLog` Protocol** while 015 is in flight: 015 only reads `RunLog.path` and `RunResult.log_path`, so it should not conflict. `tests/fakes.py` may conflict textually if 015 edits it too.
- **Redaction** rewrites any occurrence of the home prefix, including inside tool output. That is intended, but a path that merely starts with the home string (`/Users/alice2` against `/Users/alice`) is guarded by the boundary rule.

## [Guess]es

- The shells, `env`, `xargs` and `osascript` added to the denylist.
- Undeclared `Path` args refused.
- Minimal tool environment.
- No `fsync`.
- Home-folder redaction in the log, as recommended by the task's open question.
- A 2 s command grace before the run deadline.
- The tool's working directory is the output dir.
- The log fails at `begin` if the file already exists.

## Open questions for the reviewer

1. Is it OK to extend the `RunLog` Protocol with `command(record)` and add `CommandRecord` to `models.py` (decision 2)? Or would you rather keep 010's Protocol and send pre-formatted text through `line`?
2. Denylist scope: the task's list plus shells, `env`, `xargs` and `osascript`? Should `rsync` with remote targets (`host:path`) be refused as a "network upload" in the MVP, or left to the module (rsync is a planned tool)?
3. Undeclared `Path` args refused (decision 7): strict enough, or should every arg that looks like an absolute path (`str` starting with `/`) also have to be declared?
4. Should the tool search `PATH` be configurable (for example adding `/opt/homebrew/bin`), or left to the launchd plist in 017?

## Review decisions (owner, approved)

1. `RunLog.command(record)` and a picklable `CommandRecord` in `models.py`, as planned.
2. Denylist accepted as proposed (task list plus `sh bash zsh dash ksh fish csh tcsh env xargs osascript`). Addition: `rsync` is refused when any argument is a remote target (`host:path`, `user@host:path`, `rsync://...`); uploads are out of the MVP. Test: `test_rsync_remote_target_refused` (local-to-local rsync args pass the check).
3. Addition: a plain `str` argument starting with `/` or `~` is refused unless it is declared in `reads`/`writes` (and so jail-checked), in addition to undeclared `Path` arguments. Declared strings are compared by their resolved path (`~` expanded). Tests: a declared path string is allowed; undeclared `/...` and `~/...` strings are refused.
4. No configurable tool search path. Task 017's launchd plist sets `PATH` to include `/opt/homebrew/bin`; mentioned in the PR.

5. Addition (after the PR opened): a plain `str` argument containing `=` has the part after its first `=` checked by the same rule, so `--out=/x` and `--out=~/x` must be declared (and `~` can never pass the jail). `--mode=fast` is unaffected. Tests: `test_option_embedded_path_undeclared_refused`, `test_option_embedded_tilde_path_refused`, `test_option_embedded_declared_path_allowed`, `test_option_without_path_allowed`, `test_separate_option_path_still_needs_declaring`.

All `[Guess]` items above are accepted.
