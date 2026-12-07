# Plan 022 — `status.json` heartbeat with current-run progress

## Summary

The core writes `<state_dir>/status.json` for monitoring: pid, version, start time, a heartbeat, the last poll and pull result, whether the kill switch is on, the run in progress (step i of n), loaded modules, and `stopped_at` on a clean stop.
- **Heartbeat:** a small thread rewrites the file every `poll_interval_s`, so the heartbeat keeps moving during a 30-minute run.
- **Current run:** reported through a `RunLog` wrapper (`TrackingRunLog`). The runner already calls `begin`/`step`/`finish` in the daemon process, so neither the runner nor the orchestrator changes.
- **Ownership:** one `StatusTracker` holds the snapshot under a lock and writes it atomically on every change. Write errors are logged and never stop a cycle or a run.

## Steps

1. **Models** (`models.py`): `SyncState`, `CurrentRun`, `ModuleStatus`, `DaemonStatus` and `STATUS_FILE`. Tests in `tests/test_models.py`: round-trip through JSON, unknown fields rejected, `schema_version` defaults to 1. Then implement.
2. **`write_status`**: tests for the atomic write (no temp file left, parses back) and for an unwritable dir raising `OSError`. Implement in `status.py`.
3. **`StatusTracker`**: tests for each method (below) with `FakeClock` and a real file in `tmp_path`. Implement.
4. **`TrackingRunLog`**: tests with the existing `FakeRunLog` as the inner log: calls are forwarded in order, and progress shows in the file. Implement.
5. **`Heartbeat`**: one test with a real thread at a 0.05 s interval. Implement.
6. **Wiring** (`daemon.py`): daemon tests first (below), then wire `build_daemon`/`Daemon`.
7. Specs, `make check`, coverage of `status.py` (100%).

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/models.py` | `SyncState(ok, at, error)`, `CurrentRun(run_id, task_id, step, steps, started_at)`, `ModuleStatus(id, version, state, problems)`, `DaemonStatus(schema_version=1, core_version, pid, started_at, heartbeat_at, last_poll_at, last_sync, paused, current_run, modules, stopped_at)`; `STATUS_FILE = "status.json"` |
| `src/claudechestra/status.py` (new) | `write_status(path, status)`; `StatusTracker`; `TrackingRunLog`; `Heartbeat` |
| `src/claudechestra/daemon.py` | `build_daemon` builds the tracker and wraps the run-log factory; `Daemon(..., status: StatusTracker)` writes the first status in `startup`, reports each cycle, runs the heartbeat in `run_forever`, and writes `stopped_at` in `finally` |
| `tests/fake_module_ops/skills.py`, `claudechestra.toml` | new skill `ops.wait` (risk `write`): writes `started` in its output dir, then waits up to 30 s for a `release` file there. It crosses the process boundary, since the run's child is a spawned process and a `threading.Event` can't reach it |
| `tests/modules/test_loader.py` | the ops skill list gains `ops.wait` |
| `tests/test_status.py` (new), `tests/test_models.py`, `tests/test_daemon.py` | tests below |

### Details

- `ModuleStatus.state: str`. The loader's `ModuleState` literal lives in `modules/loader.py`, and `models.py` must not import the loader. [Guess] `str`, as the task recommends.
- `StatusTracker(path, clock, *, core_version, pid, modules)`. Its methods: `beat()`, `cycle_done(report: CycleReport)`, `run_started(plan, ctx)`, `step_started(index)`, `run_finished()`, `stopped()`, and `status` (the current snapshot, for tests). Each updates under the lock and calls `_write`, which logs `OSError` at ERROR and swallows it.
- `last_sync` comes from `report.pull` (`ok`, `error`, at = clock). `paused` comes from `report.paused`.
- `CurrentRun.step` is 0 after `begin`, then `index + 1` on `step(index)`. `run_finished()` is called from `TrackingRunLog.finish` after forwarding.
- `TrackingRunLog` forwards to `inner` first, so a tracker problem can never cost an audit-log line. It also forwards `path`, `line` and `command`.
- Composition: `run_log_factory = _tracking(_recording(partial(MarkdownRunLog, vault), run_logs), tracker)`.
- `Heartbeat(tracker, interval_s, stop)` is a daemon thread running `while not stop.wait(interval_s): tracker.beat()`. `run_forever` starts it after `startup()` and joins it after the loop.
- **`Daemon` gets a required `status` argument.** Tests that build `Daemon` directly (`test_stop_*`, `test_a_failing_cycle_*`) pass a tracker on `tmp_path`. It's required, not optional, so the composition root can't forget it.

## Tests first

`tests/test_status.py` (real files in `tmp_path`, `FakeClock`):
- `test_fresh_tracker_writes_initial_status`: `pid`, `core_version`, `started_at == heartbeat_at`, `last_poll_at is None`, `current_run is None`, modules as given.
- `test_beat_moves_only_heartbeat`
- `test_cycle_done_records_poll_sync_and_pause`: a failed pull sets `last_sync.ok=False` and the error; `paused=True` is recorded; a later ok cycle clears both.
- `test_tracking_run_log_reports_progress`: begin gives step 0 of 2; `step(0)` gives step 1; `step(1)` gives step 2; `finish` gives `current_run is None`. `FakeRunLog.entries` received every call, in order.
- `test_tracking_run_log_forwards_path_line_and_command`
- `test_stopped_sets_stopped_at_and_clears_run`
- `test_write_is_atomic`: after several writes, the dir holds only `status.json`.
- `test_write_failure_is_logged_not_raised`: the tracker on a `chmod 0o500` dir; `beat()` and `cycle_done()` don't raise; ERROR is logged.
- `test_status_json_has_only_model_keys`: the key set equals `DaemonStatus.model_fields` (no config values).
- `test_heartbeat_thread_beats_until_stopped`: a real thread at 0.05 s; `heartbeat_at` moves at least twice (with a real-time clock); the thread ends within 1 s of `stop.set()`.

`tests/test_daemon.py` (real git, the `ops` module enabled):
- `test_status_written_at_startup`: after `daemon.startup()`, `status.json` exists and `last_poll_at` is null.
- `test_status_shows_run_in_progress` (needs git): phone pushes a task planned for `ops.wait` and then approved. The daemon cycle runs in a thread. The test waits (bounded) for the `started` file under `output_root/*/`, then reads `status.json`: `current_run.task_id`, `run_id`, `step == 1`, `steps == 1`. It creates `release`, joins the thread, and `current_run` is null.
- `test_cycle_updates_last_poll_and_sync`
- `test_stopped_at_after_run_forever_returns`: stop set during the wait gives `stopped_at` set.

## Spec updates

- `specs/monitoring.md`: the `status.json` example gains `schema_version`, `heartbeat_at` and `stopped_at`; "`/health` uses `heartbeat_at`" (dead process) versus `last_poll_at` (stuck loop); the heartbeat is written every `poll_interval_s` even during a run.
- `specs/core.md` (Monitoring hooks): `status.json` is written at startup, after each cycle, on run progress, every poll interval by the heartbeat thread, and on a clean stop.
- Re-read right before editing (025 edits `monitoring.md` at the same time).

## Risks and [Guess]es

- [Guess] `ModuleStatus.state` is a `str`.
- [Guess] `schema_version` starts at 1; monitoring refuses newer versions.
- A new skill `ops.wait` in the test module (test code only).
- The heartbeat thread and the main thread both write. The lock covers the snapshot, and the rename makes each write atomic, so a reader always sees a whole file.
- Conflict risk with 025: both add to `models.py` (different places). The rebase is trivial.

## Open questions for the reviewer

None.
