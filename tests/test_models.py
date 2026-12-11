import pickle
from datetime import datetime
from typing import Any

import pytest
from pydantic import ValidationError

from claudechestra.models import (
    STATUS_FILE,
    CommandRecord,
    CurrentRun,
    DaemonStatus,
    Event,
    EventKind,
    ModuleStatus,
    Plan,
    RunResult,
    Step,
    SyncState,
    Task,
    TaskEntry,
    TaskStatus,
)


def task_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": "Agent/Tasks/master-beat.md",
        "title": "Master beat_042 for Bandcamp",
        "body": "Master to -14 LUFS.",
        "status": "planned",
        "created": "2026-12-05T21:10",
        "skill_hint": "audio",
        "inputs": ["~/Music/Bounces/beat_042.wav"],
    }
    data.update(overrides)
    return data


def step_data(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "skill": "audio.master_track",
        "inputs": {"path": "~/Music/Bounces/beat_042.wav"},
        "outputs": ["~/AgentOutput/20261205-2110-a3f9/beat_042.wav"],
        "commands": ["ffmpeg -i beat_042.wav ..."],
        "risk": "write",
    }
    data.update(overrides)
    return data


def test_task_parses_frontmatter_like_data() -> None:
    task = Task.model_validate(task_data())

    assert task.status is TaskStatus.PLANNED
    assert task.created == datetime(2026, 12, 5, 21, 10)
    assert task.run_id is None
    assert task.plan_sha is None
    assert task.owner_comment is None


@pytest.mark.parametrize("value", [s.value for s in TaskStatus])
def test_task_status_round_trips(value: str) -> None:
    status = TaskStatus(value)

    assert status == value
    assert str(status) == value
    assert Task.model_validate(task_data(status=value)).status is status


def test_task_statuses_match_spec() -> None:
    expected = ["new", "planned", "approved", "running", "done", "failed", "rejected"]
    assert [s.value for s in TaskStatus] == expected


def test_task_rejects_unknown_status() -> None:
    with pytest.raises(ValidationError):
        Task.model_validate(task_data(status="pending"))


def test_task_requires_title() -> None:
    data = task_data()
    del data["title"]
    with pytest.raises(ValidationError):
        Task.model_validate(data)


def test_task_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        Task.model_validate(task_data(colour="red"))


def test_models_are_frozen() -> None:
    task = Task.model_validate(task_data())
    with pytest.raises(ValidationError):
        task.title = "changed"  # type: ignore[misc]


@pytest.mark.parametrize("risk", ["read", "write", "destructive"])
def test_step_accepts_known_risks(risk: str) -> None:
    assert Step.model_validate(step_data(risk=risk)).risk == risk


def test_step_rejects_bad_risk() -> None:
    with pytest.raises(ValidationError):
        Step.model_validate(step_data(risk="dangerous"))


def test_plan_validates_nested_steps() -> None:
    plan = Plan.model_validate(
        {"steps": [step_data()], "summary": "Master one track", "run_id": "20261205-2110-a3f9"}
    )
    assert plan.steps[0].skill == "audio.master_track"

    with pytest.raises(ValidationError):
        Plan.model_validate(
            {"steps": [step_data(risk="x")], "summary": "s", "run_id": "20261205-2110-a3f9"}
        )


def test_run_result_status_is_done_or_failed() -> None:
    ok = RunResult(status="done", outputs=["a.wav"], errors=[], log_path="Agent/Logs/r.md")
    assert ok.status == "done"

    with pytest.raises(ValidationError):
        RunResult.model_validate(
            {"status": "running", "outputs": [], "errors": [], "log_path": "x"}
        )


@pytest.mark.parametrize("kind", list(EventKind))
def test_event_accepts_every_kind(kind: EventKind) -> None:
    event = Event(ts=datetime(2026, 12, 6, 10, 0), kind=kind, message="m")
    assert event.kind is kind
    assert event.task_id is None
    assert event.run_id is None


def test_event_kind_parses_from_string() -> None:
    event = Event.model_validate(
        {"ts": "2026-12-06T10:15:30+04:00", "kind": "sync_conflict", "message": "rebase failed"}
    )
    assert event.kind is EventKind.SYNC_CONFLICT


def test_event_rejects_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        Event.model_validate({"ts": "2026-12-06T10:15:30", "kind": "exploded", "message": "m"})


def test_command_record_is_frozen_strict_and_picklable() -> None:
    record = CommandRecord(
        tool="echo",
        argv=["hello", "/tmp/x"],
        exit_code=0,
        duration_s=0.01,
        timed_out=False,
        output_tail="hello\n",
    )
    assert pickle.loads(pickle.dumps(record)) == record
    with pytest.raises(ValidationError):
        CommandRecord.model_validate({**record.model_dump(), "extra": 1})
    with pytest.raises(ValidationError):
        record.exit_code = 1  # type: ignore[misc]


def test_task_entry_holds_task_folder_and_update_time() -> None:
    updated = datetime.fromisoformat("2026-12-07T20:00:00+04:00")
    entry = TaskEntry(task=Task.model_validate(task_data()), folder="archive", updated=updated)

    assert entry.task.title == "Master beat_042 for Bandcamp"
    assert entry.folder == "archive"
    assert entry.updated == updated
    with pytest.raises(ValidationError):
        TaskEntry.model_validate({**entry.model_dump(), "folder": "logs"})


AT = datetime.fromisoformat("2026-12-08T10:15:30+04:00")


def daemon_status(**overrides: Any) -> DaemonStatus:
    data: dict[str, Any] = {
        "core_version": "0.1.0",
        "pid": 12345,
        "started_at": AT,
        "heartbeat_at": AT,
        "last_poll_at": AT,
        "last_sync": SyncState(ok=False, at=AT, error="rebase conflict"),
        "paused": True,
        "current_run": CurrentRun(
            run_id="20261208-1015-a3f9", task_id="Agent/Tasks/x.md", step=1, steps=2, started_at=AT
        ),
        "modules": [ModuleStatus(id="audio", version="0.1.0", state="enabled", problems=[])],
    }
    data.update(overrides)
    return DaemonStatus.model_validate(data)


def test_daemon_status_round_trips_through_json() -> None:
    status = daemon_status()

    assert DaemonStatus.model_validate_json(status.model_dump_json()) == status
    assert status.schema_version == 1
    assert status.stopped_at is None
    assert STATUS_FILE == "status.json"


def test_daemon_status_minimal_defaults() -> None:
    status = DaemonStatus(core_version="0.1.0", pid=1, started_at=AT, heartbeat_at=AT)

    assert status.last_poll_at is None
    assert status.last_sync is None
    assert status.paused is False
    assert status.current_run is None
    assert status.modules == []


def test_daemon_status_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        DaemonStatus.model_validate({**daemon_status().model_dump(), "vault": "/secret/path"})


def test_task_held_kind_value() -> None:
    assert EventKind("task_held") is EventKind.TASK_HELD


def test_step_network_defaults_to_empty_for_old_plans() -> None:
    step = Step.model_validate(
        {"skill": "a.b", "inputs": {}, "outputs": [], "commands": [], "risk": "read"}
    )
    assert step.network == []
