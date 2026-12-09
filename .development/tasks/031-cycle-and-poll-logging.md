# 031: Log what happens during a poll cycle

## Context

The daemon log (`~/Library/Logs/claudechestra/core.log`, `daemon.configure_logging`, fixed at INFO) shows only one line per cycle. `Daemon.run_cycle` writes it after the cycle ends:

```
INFO claudechestra.daemon: cycle: pull=ok paused=False handled=1 failed=0 archived=0 committed=True push=ok
```

Here is the live check from 2026-12-08 (`claudechestra-vault-test`). Between two summary lines you see a few notifier events and nothing else. The log doesn't show:

- when a cycle **started**, how long it took, or which cycle it was. A cycle that plans or runs a task can take minutes, and while it runs the log is silent.
- what the **pull** brought in (whether `HEAD` moved, which files changed) and how long the pull took.
- what **poll** found: which task notes, with which statuses, and how many were held. `store.py` logs held notes, but nothing logs the tasks that were returned.
- which **task** is being handled right now, and its status before and after.
- what was **archived**, and what was **committed** (the message and how many paths).
- whether the daemon is **sleeping**, and until when.

When a cycle looks stuck or does nothing, the only way to debug it is to read `status.json` or add prints. Problems are already logged (pull failure, commit failure, handler exceptions, planner errors) and need no change.

Relevant code:
- `poller.py::Poller.run_cycle`: pull → kill switch → `store.poll()` + held → `handler.handle` per task → `store.archive` → `committer.commit` → `committer.push`. Its module logger is `log`.
- `poller.py::AgentCommitter.commit/push`: commit returns a bool, and push logs only on failure.
- `daemon.py::Daemon.run_cycle` (the summary line), `Daemon.run_forever` (the loop and `stop.wait`), `configure_logging` (level hard-coded to INFO).
- `vault/git.py::VaultSync`: `pull()` returns `SyncResult(ok, conflict, error)`, which doesn't tell you whether anything came in.
- `config.py::CoreConfig`: no logging setting.
- `cli.py::run`: loads the config, then calls `configure_logging`, so the config can set the level.
- Spec: `claudechestra-develop/specs/core.md` (the CLI table row for `run`, which describes the log file; the config section).

Constraints:
- Logs must never contain note bodies, owner comments, plan text, secrets or config values. Log only task ids, vault-relative paths, statuses, counts, short SHAs, durations and commit messages (the agent writes those itself, `agent: planned foo`). Paths and ids can show note titles; that is accepted (decided 2026-12-09), and the log lives outside the vault on the owner's Mac.
- The log rotates at 5 × 1 MB. At `poll_interval_s=45`, an idle daemon runs about 1900 cycles a day, so idle cycles must stay at **one line** at the default level.

## Reasoning

Options considered:
- **Log everything at INFO.** Rejected. Idle cycles would write 5–8 lines each, about 15k lines a day, and the rotated log would cover only a few days.
- **Use events for this.** Rejected. Events are the monitoring contract (`models.py`, shared with claudechestra-monitoring), and they cover task, run, sync and module happenings, not internal steps. Adding kinds for "pull started" would grow a public schema for debug output.
- **INFO for things that changed something, DEBUG for the step-by-step trace, plus a `log_level` config setting.** Chosen. The default log gains only the lines that matter: a pull that moved `HEAD` (with the changed paths), the tasks found, archived tasks and commits. An idle cycle stays at one summary line, kept at INFO so `tail -f` shows the daemon ticking (decided 2026-12-09). Setting `log_level = "DEBUG"` gives the full trace when debugging, with no code change and no restart flag.

Level rules:

| What | Level |
|---|---|
| Cycle start (`cycle 12 started`) | DEBUG |
| Pull ok, `HEAD` unchanged, with duration | DEBUG |
| Pull ok, `HEAD` moved: `pulled abc1234..def5678 (0.8 s): Agent/Tasks/foo.md, Inbox/bar.md` (all changed paths, at most 10, then `and N more`) | INFO |
| Poll: `poll: 2 tasks (foo=new, bar=approved), 1 held` | INFO if there are tasks, else DEBUG |
| Per task: `handling foo (new)` before, `foo: new -> planned (1.3 s)` after | DEBUG; the status change itself is already an INFO event via `LogNotifier` |
| Archived ids | INFO when there are any |
| Commit: `committed "agent: planned foo" (3 paths)` | INFO; "nothing to commit" is DEBUG |
| Push ok | DEBUG (a failure is already INFO) |
| Summary line: adds `cycle=N` and `took=1.2s` | INFO, also for idle cycles (unchanged otherwise) |
| `sleeping 45 s` before the next cycle | DEBUG |

## Implementation

Tests first. Use `caplog` with the real objects already in `tests/test_poller.py` (temp git repos, `FakePlanner`, `FakeRunner`, `FakeNotifier`). No mocks. For durations, inject a timer (`timer: Callable[[], float] = time.monotonic`) so tests can pass a fake that steps by a fixed amount and assert exact text.

`tests/test_poller.py`:
1. An idle cycle (no tasks, nothing pulled) logs nothing at INFO from `claudechestra.poller`. At DEBUG it logs the cycle start, the pull, the empty poll and "nothing to commit".
2. A pull that brings in an owner commit logs `pulled <old>..<new>` at INFO, with 7-char SHAs that match the repo and the paths the commit changed. A pull that changes more than 10 paths lists the first 10 (sorted) and `and N more`.
3. A cycle with a `new` task logs at INFO the poll line with `<stem>=new`, and the commit line with the message and path count. At DEBUG it logs `handling <id> (new)` and `<id>: new -> planned`.
4. A cycle that archives a `done` task logs the archived id at INFO.
5. A handler that raises still logs `handling <id>` at DEBUG, and the existing exception log stays as it is (no duplicate line).
6. No log record contains the note body text or the owner comment (write a unique marker into the note and assert it never appears in `caplog.text` at DEBUG).

`tests/test_daemon.py`:
7. The summary line includes `cycle=1`, then `cycle=2`, and `took=` with the fake timer's value.
8. `run_forever` logs `sleeping <interval> s` at DEBUG between cycles.
9. `configure_logging(..., level="DEBUG")` sets the `claudechestra` logger to DEBUG. The default stays INFO.

`tests/test_config.py`:
10. `log_level` defaults to `"INFO"`, accepts `"DEBUG"`/`"INFO"`/`"WARNING"` and rejects anything else.

`tests/test_cli.py`:
11. `run --once` with `log_level = "DEBUG"` in the config writes DEBUG lines to the log file (uses the existing `RunDeps` test setup with `log_file` in `tmp_path`).

Code:
- `vault/git.py`: add `VaultSync.head() -> str | None`, the current `HEAD` SHA (`None` in an empty repo), and `VaultSync.changed_paths(old: str, new: str) -> list[str]` (`git diff --name-only old new`, sorted, vault-relative). `SyncResult` stays as it is. A failure in either is logged at WARNING and never fails the cycle; tests cover it.
- `poller.py`:
  - `Poller` takes `timer` (default `time.monotonic`).
  - In `run_cycle`, read `head()` before and after the pull and log as in the table. Log the poll result, and each task before and after `handle` (the status after comes from the `store.get` that is already there), plus archived ids.
  - `AgentCommitter.commit` logs the message and path count on success, or "nothing to commit" at DEBUG. `push` logs ok at DEBUG.
- `daemon.py`:
  - `Daemon` counts cycles, logs the start at DEBUG, and adds `cycle=` and `took=` to the summary line. `run_forever` logs the sleep at DEBUG. `Daemon` takes `timer` too.
  - `configure_logging(log_file, *, stderr, level="INFO")`.
- `config.py`: `log_level: Literal["DEBUG", "INFO", "WARNING"] = "INFO"`.
- `cli.py::run`: pass `core_config.log_level` to `configure_logging`.
- Spec (`claudechestra-develop/specs/core.md`): add `log_level` to the config keys, and add one sentence to the `run` row or the notes under it: "Each cycle logs one INFO summary line (`cycle=N`, duration). Pulls that moved `HEAD` (with up to 10 changed paths), tasks found, archives and commits are logged at INFO, and the step-by-step trace at DEBUG (`log_level`). Logs hold ids, paths, statuses, counts and SHAs only, never note text." Mark the level split [Guess].

## Acceptance criteria

- Tests 1–11 pass, `make check` passes, and the changed lines in `poller.py`, `daemon.py`, `config.py`, `cli.py` and `vault/git.py` are 100% covered.
- At the default level, an idle cycle writes exactly one line to `core.log`.
- No log line contains note text, owner comments, plan text or config values (test 6).
- Existing log lines for errors (pull failed, commit failed, handler exception, planner error) are unchanged.
- The spec is updated in the same PR.

## Out of scope

- New event kinds or any change to `events.jsonl` / `status.json` schemas.
- Logging inside the planner or runner. The planner request line and the run log notes already cover those.
- A CLI flag for the level (`run --log-level`). The config setting is enough for launchd; add a flag later if needed.
- Structured (JSON) logging, or a different log location or rotation.

## Decisions

- The idle summary line stays at INFO (owner, 2026-12-09). Liveness is also in `status.json`, but the log line is useful in `tail -f` during live checks.
- The pull line lists the changed paths, capped at 10 (owner, 2026-12-09).

## Open questions

- None.
