"""``status.json``: the daemon heartbeat and run progress that monitoring reads."""

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from claudechestra.interfaces import RunContext, RunLog
from claudechestra.models import (
    STATUS_FILE,
    CommandRecord,
    DaemonStatus,
    ModuleStatus,
    Plan,
    RunResult,
    Step,
)
from claudechestra.poller import CycleReport
from claudechestra.status import Heartbeat, StatusTracker, TrackingRunLog, write_status
from claudechestra.vault.git import SyncResult
from tests.fakes import FakeClock, FakeRunLog

MODULES = [ModuleStatus(id="fake", version="0.3.0", state="enabled")]
CTX = RunContext(run_id="r1", task_id="Agent/Tasks/x.md", output_dir=Path("/out/r1"))


def step(name: str) -> Step:
    return Step(skill=name, inputs={}, outputs=[], commands=[], risk="write")


PLAN = Plan(steps=[step("fake.a"), step("fake.b")], summary="two steps", run_id="r1")


def tracker(folder: Path, clock: FakeClock) -> StatusTracker:
    return StatusTracker(folder / STATUS_FILE, clock, core_version="0.1.0", pid=42, modules=MODULES)


def read(folder: Path) -> DaemonStatus:
    return DaemonStatus.model_validate_json((folder / STATUS_FILE).read_text())


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


# --- write_status ----------------------------------------------------------------------------


def test_write_status_is_atomic(tmp_path: Path, clock: FakeClock) -> None:
    status = DaemonStatus(core_version="0.1.0", pid=1, started_at=clock(), heartbeat_at=clock())

    for _ in range(3):
        write_status(tmp_path / STATUS_FILE, status)

    assert [p.name for p in tmp_path.iterdir()] == [STATUS_FILE]
    assert read(tmp_path) == status


def test_failed_write_status_leaves_no_temp_file(tmp_path: Path, clock: FakeClock) -> None:
    status = DaemonStatus(core_version="0.1.0", pid=1, started_at=clock(), heartbeat_at=clock())
    target = tmp_path / STATUS_FILE
    (target / "blocker").mkdir(parents=True)  # a non-empty directory cannot be replaced

    with pytest.raises(IsADirectoryError):
        write_status(target, status)

    assert [p.name for p in tmp_path.iterdir()] == [STATUS_FILE]


# --- StatusTracker ---------------------------------------------------------------------------


def test_fresh_tracker_writes_initial_status(tmp_path: Path, clock: FakeClock) -> None:
    tracker(tmp_path, clock)

    status = read(tmp_path)
    assert (status.pid, status.core_version) == (42, "0.1.0")
    assert status.started_at == status.heartbeat_at == clock()
    assert status.last_poll_at is None
    assert status.current_run is None
    assert status.modules == MODULES


def test_beat_moves_only_heartbeat(tmp_path: Path, clock: FakeClock) -> None:
    t = tracker(tmp_path, clock)
    clock.advance(timedelta(seconds=45))

    t.beat()

    status = read(tmp_path)
    assert status.heartbeat_at == clock()
    assert status.started_at == clock() - timedelta(seconds=45)
    assert status.last_poll_at is None


def test_cycle_done_records_poll_sync_and_pause(tmp_path: Path, clock: FakeClock) -> None:
    t = tracker(tmp_path, clock)

    t.cycle_done(CycleReport(pull=SyncResult(ok=False, error="conflict"), paused=True))
    status = read(tmp_path)
    assert status.last_poll_at == clock()
    assert status.last_sync is not None
    assert (status.last_sync.ok, status.last_sync.error) == (False, "conflict")
    assert status.paused is True

    t.cycle_done(CycleReport(pull=SyncResult(ok=True)))
    status = read(tmp_path)
    assert status.last_sync is not None
    assert (status.last_sync.ok, status.last_sync.error) == (True, None)
    assert status.paused is False


def test_tracking_run_log_reports_progress(tmp_path: Path, clock: FakeClock) -> None:
    t = tracker(tmp_path, clock)
    inner = FakeRunLog(CTX)
    log: RunLog = TrackingRunLog(inner, t)

    log.begin(PLAN, CTX)
    run = read(tmp_path).current_run
    assert run is not None
    assert (run.run_id, run.task_id, run.step, run.steps) == ("r1", "Agent/Tasks/x.md", 0, 2)
    assert run.started_at == clock()

    log.step(0, PLAN.steps[0])
    assert read(tmp_path).current_run == run.model_copy(update={"step": 1})
    log.step(1, PLAN.steps[1])
    assert read(tmp_path).current_run == run.model_copy(update={"step": 2})

    log.finish(RunResult(status="done", outputs=[], errors=[], log_path=inner.path))
    assert read(tmp_path).current_run is None
    assert inner.entries[:3] == ["begin r1", "step 1 fake.a", "step 2 fake.b"]


def test_tracking_run_log_forwards_path_line_and_command(tmp_path: Path, clock: FakeClock) -> None:
    inner = FakeRunLog(CTX)
    log = TrackingRunLog(inner, tracker(tmp_path, clock))
    record = CommandRecord(
        tool="echo", argv=["hi"], exit_code=0, duration_s=0.1, timed_out=False, output_tail="hi"
    )

    log.line("hello")
    log.command(record)

    assert log.path == inner.path
    assert inner.entries == ["hello", "$ echo hi -> 0"]


def test_stopped_sets_stopped_at_and_clears_run(tmp_path: Path, clock: FakeClock) -> None:
    t = tracker(tmp_path, clock)
    t.run_started(PLAN, CTX)
    clock.advance(timedelta(minutes=1))

    t.stopped()

    status = read(tmp_path)
    assert status.stopped_at == clock()
    assert status.current_run is None


def test_status_json_has_only_model_keys(tmp_path: Path, clock: FakeClock) -> None:
    tracker(tmp_path, clock).cycle_done(CycleReport(pull=SyncResult(ok=True)))

    data = json.loads((tmp_path / STATUS_FILE).read_text())

    assert set(data) == set(DaemonStatus.model_fields)


def test_write_failure_is_logged_not_raised(
    tmp_path: Path, clock: FakeClock, caplog: pytest.LogCaptureFixture
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    folder = tmp_path / "state"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        with caplog.at_level(logging.ERROR):
            t = tracker(folder, clock)
            t.beat()
            t.cycle_done(CycleReport(pull=SyncResult(ok=True)))
    finally:
        folder.chmod(0o700)

    assert any("status" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)
    assert t.status.last_poll_at == clock()


def test_missing_state_dir_is_created(tmp_path: Path, clock: FakeClock) -> None:
    tracker(tmp_path / "state", clock)

    assert (tmp_path / "state" / STATUS_FILE).is_file()


# --- Heartbeat -------------------------------------------------------------------------------


def test_heartbeat_thread_beats_until_stopped(tmp_path: Path) -> None:
    t = StatusTracker(
        tmp_path / STATUS_FILE,
        lambda: datetime.now().astimezone(),
        core_version="0.1.0",
        pid=1,
        modules=[],
    )
    first = read(tmp_path).heartbeat_at
    stop = threading.Event()
    beats: set[datetime] = set()

    thread = Heartbeat(t, 0.05, stop)
    thread.start()
    deadline = time.monotonic() + 5
    while len(beats) < 2 and time.monotonic() < deadline:
        beats.add(read(tmp_path).heartbeat_at)
        beats.discard(first)
        time.sleep(0.01)
    stop.set()
    thread.join(1)

    assert len(beats) >= 2
    assert not thread.is_alive()
