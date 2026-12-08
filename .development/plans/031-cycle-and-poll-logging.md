# Plan 031: Log what happens during a poll cycle

## Summary

At INFO, the daemon logs whatever changed something:
- a pull that moved `HEAD`, with up to 10 changed paths;
- the tasks the poll found;
- archived tasks;
- commits.

The step-by-step trace is at DEBUG: cycle start, pull time, each task before and after `handle`, "nothing to commit", push ok and the sleep. The summary line gains `cycle=N` and `took=…` and stays at INFO, so an idle cycle writes one line. A new config key `log_level` (`DEBUG`/`INFO`/`WARNING`, default `INFO`) sets the level of the `claudechestra` logger. Logs hold ids, paths, statuses, counts, SHAs, durations and commit messages, never note text.

## Steps

1. **Plan commit:** this file.
2. **`VaultSync.head` / `changed_paths`** (tests in `tests/vault/test_git.py`, real temp repos from `tests/gitrepo.py`):
   - `test_head_is_none_in_an_empty_repo` and `test_head_is_the_current_sha` (compare with `git rev-parse HEAD`).
   - `test_changed_paths_lists_files_between_two_commits_sorted`: two files changed in one owner commit, listed sorted and vault-relative.
   - Code: `head() -> str | None` uses `git rev-parse --verify -q HEAD` and returns `None` on a non-zero exit. `changed_paths(old, new) -> list[str]` uses `git diff --name-only old new` through `_checked`, so a failure raises `GitError`.
3. **`log_level` config** (`tests/test_config.py`):
   - `test_log_level_defaults_to_info`, and `test_log_level_accepts_known_levels` (parametrized DEBUG/INFO/WARNING).
   - `test_log_level_rejects_unknown`: `"TRACE"` raises `ConfigError`.
   - Code: `log_level: Literal["DEBUG", "INFO", "WARNING"] = "INFO"` on `CoreConfig`.
4. **Poller logging** (`tests/test_poller.py`, using the existing `World`/`make_world` and `caplog`; filter records on `logger="claudechestra.poller"`):
   - `test_idle_cycle_logs_nothing_at_info` (test 1). At DEBUG the same cycle logs `pull ok`, `poll: 0 tasks` and `nothing to commit`.
   - `test_pull_that_moves_head_logs_shas_and_paths` (test 2). An owner commit from the phone, then a cycle, gives `pulled <old7>..<new7>`, a duration and the path.
   - `test_pull_with_many_paths_lists_ten_and_the_rest` (test 2b). An owner commit touches 12 files outside `Agent/Tasks/` (e.g. `Notes/n00.md`…`n11.md`). The line lists the first 10 sorted, then `and 2 more`.
   - `test_cycle_with_a_new_task_logs_poll_and_commit` (test 3). INFO gives `poll: 1 tasks (<stem>=new)` and `committed "agent: planned <stem>" (N paths)`. DEBUG gives `handling <id> (new)` and `<id>: new -> planned`.
   - `test_archive_is_logged` (test 4). A `done` task past the archive age gives `archived <id>`. I'll reuse the archive setup from the existing archive test.
   - `test_failing_handler_logs_handling_once` (test 5). `Handler(raise_for=…)` logs `handling <id>` at DEBUG. The existing `handling <id> failed` exception record still appears exactly once.
   - `test_logs_never_contain_note_text` (test 6). The note body and an `## Owner comment` carry a unique marker. At DEBUG, after planning, the marker is not in `caplog.text`.
   - `test_changed_paths_failure_is_a_warning_not_a_crash`. The `VaultSync` has a `run` wrapper (a plain function, not a mock) that fails `diff --name-only`. The cycle still completes and a WARNING is logged.
   - Code: `Poller.__init__` gets `timer: Callable[[], float] = time.monotonic`. `run_cycle` reads `head()` before and after the pull, calls `_log_pull` (INFO when moved, DEBUG otherwise; catches `GitError`/`TimeoutExpired` → WARNING) and `_log_poll`, wraps each task with `handling` / `old -> new (took)` at DEBUG, and logs archived ids at INFO. `AgentCommitter.commit` logs `committed "<msg>" (N paths)` at INFO or `nothing to commit` at DEBUG. `push` logs `push ok` at DEBUG.
5. **Daemon logging and level** (`tests/test_daemon.py`):
   - `test_summary_line_counts_cycles_and_time` (test 7). Uses a `Daemon` with the existing stub cycle and a fake timer stepping 1.5 s: `cycle 1 done in 1.5s:`, then `cycle 2 done`.
   - `test_run_forever_logs_the_sleep` (test 8). At DEBUG it logs `sleeping <interval> s`.
   - `test_configure_logging_level` (test 9). `level="DEBUG"` sets the `claudechestra` logger to DEBUG, and the default stays INFO. Handlers are removed after the test, like in the existing `configure_logging` tests.
   - Code: `Daemon.__init__` gets `timer` and keeps a cycle counter. `run_cycle` logs `cycle N started` at DEBUG and adds `cycle=%d … took=%.1fs` to the summary. `run_forever` logs the sleep at DEBUG. `configure_logging(log_file, *, stderr, level="INFO")`.
6. **CLI** (`tests/test_cli.py`):
   - `test_run_once_with_debug_level_writes_debug_lines` (test 11). The config has `log_level = "DEBUG"` and `run --once`. The log file contains ` DEBUG ` and `cycle 1 started`.
   - Code: `cli.run` passes `core_config.log_level`.
7. **Verify:** `make check`, plus `uv run pytest --cov=claudechestra --cov-report=term-missing`. New lines in the changed modules must be 100% covered.
8. **Spec** (`claudechestra-develop`, its own branch `031-cycle-and-poll-logging` and its own PR, as for 030). In `specs/core.md`, add `log_level = "INFO"` to the config keys and the logging sentence from the task to the `run` row, marked [Guess].
9. **Push and PR** into `develop`.

## Files touched

- `src/claudechestra/vault/git.py`: adds `VaultSync.head()` and `VaultSync.changed_paths(old, new)`.
- `src/claudechestra/poller.py`: adds the `Poller(timer=...)` parameter, the cycle logging, and the commit and push logging in `AgentCommitter`.
- `src/claudechestra/daemon.py`: adds `Daemon(timer=...)`, the cycle counter, the summary fields and the sleep log, and gives `configure_logging(..., level=)` its `level` parameter.
- `src/claudechestra/config.py`: adds `log_level`.
- `src/claudechestra/cli.py`: passes the level to `configure_logging`.
- Tests: `tests/vault/test_git.py`, `tests/test_config.py`, `tests/test_poller.py`, `tests/test_daemon.py`, `tests/test_cli.py`.
- No Protocol changes. `Cycle`, `TaskHandler` and `TouchedPaths` stay as they are. `build_daemon` uses the default timers.

## Log lines (exact formats)

| Logger | Level | Format |
|---|---|---|
| daemon | DEBUG | `cycle 3 started` |
| poller | INFO | `pulled 1a2b3c4..5d6e7f8 (0.8s): Agent/Tasks/foo.md, Notes/bar.md` (≤10, then `, and N more`) |
| poller | DEBUG | `pull ok, nothing new (0.4s)` |
| poller | INFO / DEBUG (none) | `poll: 2 tasks (foo=new, bar=approved), 1 held` |
| poller | DEBUG | `handling Agent/Tasks/foo.md (new)` / `Agent/Tasks/foo.md: new -> planned (1.3s)` |
| poller | INFO | `archived Agent/Tasks/old.md` (one line per archived task) |
| poller | INFO / DEBUG | `committed "agent: planned foo" (3 paths)` / `nothing to commit` |
| poller | DEBUG | `push ok` |
| daemon | INFO | `cycle 3 done in 1.2s: pull=ok paused=False handled=1 …` (existing fields unchanged) |
| daemon | DEBUG | `sleeping 45 s` |

The poll line names tasks by their file stem, as commit messages do, to keep it short. The per-task lines use the full id.

## Risks and [Guess]es

- [Guess] The INFO/DEBUG split in the task's table is implemented exactly as written.
- [Guess] The pull path list is capped at 10, sorted, then `, and N more`. The paths include any vault file the owner changed, not only `Agent/Tasks/` (decided 2026-12-09).
- [Guess] The poll line is INFO when it finds tasks or held notes, and DEBUG when it finds none.
- Risk: the summary line changes format. Nothing parses `core.log`: monitoring reads `status.json` and events. Only tests check the text, and I'll update any that match `cycle:`.
- Risk: two extra `git rev-parse` calls per cycle, and one `git diff` when `HEAD` moved. They're cheap and local.
- Risk: a `HEAD` read failure (e.g. a timeout) must never fail the cycle. `head()` returns `None`, and `None` before or after the pull skips the moved/unchanged line.

## Open questions

- Summary format: `cycle 3 done in 1.2s: pull=ok paused=False …` rather than the task's `cycle=3 took=1.2s`. They carry the same information and the first reads better in `tail -f`. Is that OK?
