# 022 — `status.json` heartbeat with current-run progress

## Context

The second core file for Phase 1b monitoring (the first is the event log, task 021). Spec: `../claudechestra-develop/specs/monitoring.md` ("What the core must provide", the `status.json` example) and `../claudechestra-develop/specs/core.md` (Monitoring hooks). Monitoring uses it to answer "is the daemon alive?", "what is it doing now?" and "which modules are loaded?". Its `/health` turns `down` when the heartbeat is older than 3× the poll interval.

The owner decided (2026-12-07) to do the heartbeat and the current-run progress in **one task**.

What exists:
- `Daemon.run_forever` (`daemon.py`) runs `Poller.run_cycle()` every `poll_interval_s`; `CycleReport` has `pull`, `paused`, `push`, etc.
- A run blocks the cycle: `Orchestrator._approve` calls `LocalRunner.run`, which can take up to `run_timeout_s` (30 min). The runner calls `RunLog.begin(plan, ctx)`, `RunLog.step(index, step)` and `RunLog.finish(result)` **in the daemon process** (`runner/local.py`; the child job reports `StepStarted` and the parent calls `log.step`).
- `build_daemon` already wraps the run-log factory (`_recording`) to record log paths; the same seam can report run progress.
- `LoadReport` (modules/loader.py) has each module's id, version, state and problems.

## Reasoning

**The heartbeat must not depend on the cycle.** If `status.json` were written only after each cycle, a 30-minute run would make the heartbeat stale and monitoring would report `down` while the daemon is working fine. So there are two times:
- `heartbeat_at`: "the process is alive". A small daemon thread rewrites the file every `poll_interval_s`, independent of the loop.
- `last_poll_at`: "the loop is making progress". Set after each cycle.

Monitoring can then tell "dead" (stale heartbeat) from "stuck" (fresh heartbeat, stale poll, no run in progress or a run past its timeout). The heartbeat thread only rewrites the in-memory snapshot; it never touches git or the vault.

**Current run via the run-log seam**, not by changing `Runner` or `Orchestrator`: a `RunLog` wrapper calls the tracker on `begin` (run id, task id, steps, started_at, step 0), `step` (current step = index + 1) and `finish` (clear). This adds no new interface and only changes the composition root.

**One `StatusTracker` owns the snapshot**, holding a lock because two threads write. Each change writes the file atomically (temp file in the same dir, `fsync`, `os.replace`), like `MarkdownTaskStore._write`. Writes happen only on a real change plus every heartbeat tick, so a few small writes a minute.

**Schema in `models.py`** (spec: monitoring imports it rather than redefining it). `extra="forbid"` like other core models, plus a `schema_version: int = 1` field, so monitoring can refuse a file from a newer core with a clear error instead of a validation dump.

**No config values in the file** (spec rule). The poll interval and run timeout are config values. Monitoring reads them from `config.toml` itself through core's `load_config` (and task 024 makes the shared file valid for both). Only runtime facts go in `status.json`.

**Writer failures never stop the daemon**: log at ERROR and carry on, like the event log.

**On clean shutdown** write a last status with `stopped_at` set, so monitoring can say "stopped" instead of waiting 3 intervals. After a crash or `kill -9` there is no `stopped_at`, and the stale heartbeat does the job.

## Implementation

### Files

```
src/claudechestra/models.py          # DaemonStatus, SyncState, CurrentRun, ModuleStatus
src/claudechestra/status.py          # StatusTracker, write_status (atomic), Heartbeat thread
src/claudechestra/daemon.py          # wiring: tracker, run-log wrapper, after-cycle update, heartbeat, stop
tests/test_status.py
tests/test_daemon.py
```

### Models (models.py)

```python
class SyncState(_Model):
    ok: bool
    at: datetime
    error: str | None = None

class CurrentRun(_Model):
    run_id: str
    task_id: str
    step: int          # 1-based step now running; 0 before the first step starts
    steps: int
    started_at: datetime

class ModuleStatus(_Model):
    id: str
    version: str | None
    state: str         # loader state, e.g. "enabled", "disabled", "error"
    problems: list[str] = []

class DaemonStatus(_Model):
    schema_version: int = 1
    core_version: str
    pid: int
    started_at: datetime
    heartbeat_at: datetime
    last_poll_at: datetime | None = None
    last_sync: SyncState | None = None   # the last pull's result
    paused: bool = False
    current_run: CurrentRun | None = None
    modules: list[ModuleStatus] = []
    stopped_at: datetime | None = None
```

`STATUS_FILE = "status.json"` constant next to them (or in `status.py`, but importable by monitoring).

### `status.py`

- `write_status(path, status)`: atomic write of `status.model_dump_json(indent=2)`.
- `StatusTracker(path, clock, *, core_version, pid, modules)`: holds the current `DaemonStatus` under a lock; every method updates it and writes.
  - `beat()`: `heartbeat_at = clock()`.
  - `cycle_done(report: CycleReport)`: `last_poll_at`, `last_sync` from `report.pull`, `paused`.
  - `run_started(plan, ctx)`, `step_started(index)`, `run_finished()`.
  - `stopped()`: `stopped_at`, `current_run = None`.
  - Write errors (OSError) are logged, never raised.
- `TrackingRunLog(inner: RunLog, tracker)`: implements `RunLog`; forwards every call to `inner` and reports `begin`/`step`/`finish` to the tracker. Forward to `inner` first. If the tracker fails, the run must still go on (the tracker already swallows write errors).
- `Heartbeat(tracker, interval_s, stop: threading.Event)`: a daemon thread calling `tracker.beat()` every `interval_s` until `stop` is set. Keep it a few lines; tests drive `tracker.beat()` directly and only one test starts the real thread with a short interval.

### Wiring (daemon.py)

- `build_daemon` creates the tracker (state dir from config, `os.getpid()`, modules from the `LoadReport`) and wraps the run-log factory with `TrackingRunLog` (composed with the existing `_recording`).
- `Daemon` gets the tracker. `run_cycle` calls `tracker.cycle_done(report)`, and `run_forever` starts the heartbeat with the same `stop` event and calls `tracker.stopped()` on the way out (in `finally`).
- `Daemon.startup` writes the first status (heartbeat now, no poll yet), so monitoring sees the daemon from the first second.

### Tests to write first

`tests/test_status.py` (real files in `tmp_path`, `FakeClock` from task 018):
- A fresh tracker writes a status that parses back as `DaemonStatus` with `pid`, `core_version`, `started_at`, `heartbeat_at` and no `last_poll_at`.
- `cycle_done` with a failed pull sets `last_sync.ok = False` and the error; with paused sets `paused`.
- `TrackingRunLog`: begin → `current_run` with `step 0` of n; step(0) → `step 1`; step(1) → `step 2`; finish → `current_run` is `None`. Every call also reached the inner fake run log, in order.
- `beat()` moves only `heartbeat_at`; `last_poll_at` stays.
- Atomic write: no temp file is left after a write, and a write into a read-only dir logs and does not raise.
- `stopped()` sets `stopped_at` and clears `current_run`.
- The JSON contains no keys outside the model (no config values): compare key sets.
- One test with the real `Heartbeat` thread at a 0.05 s interval: the heartbeat moves at least twice, and the thread exits after `stop.set()`.

`tests/test_daemon.py`:
- With the e2e deps (`tests/rundeps.py`) and a fake runner step that blocks until the test releases it, `status.json` shows `current_run` with the right run id, task id and step while the run is in progress, and `null` after it finishes. Use an `Event`, not sleeps.
- After `run_forever` returns (stop set), `stopped_at` is set.

## Acceptance criteria

- `status.json` exists from startup, is rewritten after every cycle and at least every `poll_interval_s`, and shows the run in progress with its step.
- The heartbeat keeps moving during a long run (named test).
- A write failure never stops a cycle or a run (named test).
- `make check` passes; `status.py` coverage 100%.
- Specs updated in the same PR: `monitoring.md` (the `status.json` example gains `schema_version`, `heartbeat_at`, `stopped_at`; the health rule uses `heartbeat_at`) and `core.md` (Monitoring hooks).
- PR into `develop`.

## Out of scope

- Event log (021). Monitoring's health logic (monitoring repo).
- A `claudechestra status` CLI command reading the file (could come later; not needed for 1b).

## Open questions

- `ModuleStatus.state` as a plain `str` or the loader's `Literal`? Recommend reusing the loader's literal if it is already a type alias; otherwise `str`, and keep `models.py` free of loader imports.
