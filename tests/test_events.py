"""The event log for monitoring: one JSON line per event, one file per local day."""

import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from claudechestra.events import EVENTS_DIR, JsonlEventLog, RecordingNotifier, event_files
from claudechestra.interfaces import EventSink, Notifier
from claudechestra.models import Event, EventKind, Plan, Task, TaskStatus
from tests.fakes import FakeEventSink, FakeNotifier

TZ = datetime.fromisoformat("2026-12-07T00:00:00+04:00").tzinfo
DAY = datetime(2026, 12, 7, 15, 30, tzinfo=TZ)


def event(ts: datetime = DAY, kind: EventKind = EventKind.TASK_PLANNED) -> Event:
    return Event(ts=ts, kind=kind, task_id="Agent/Tasks/x.md", run_id="r1", message="2 steps")


def lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines(keepends=True)


def test_protocols_are_satisfied(tmp_path: Path) -> None:
    sinks: list[EventSink] = [JsonlEventLog(tmp_path), FakeEventSink()]
    notifier: Notifier = RecordingNotifier(FakeEventSink(), FakeNotifier())
    assert len(sinks) == 2
    assert isinstance(notifier, RecordingNotifier)
    assert EVENTS_DIR == "events"


# --- JsonlEventLog ---------------------------------------------------------------------------


def test_one_event_one_line(tmp_path: Path) -> None:
    JsonlEventLog(tmp_path).record(event())

    [line] = lines(tmp_path / "events-2026-12-07.jsonl")
    assert line.endswith("\n")
    assert Event.model_validate_json(line) == event()


def test_date_comes_from_local_ts(tmp_path: Path) -> None:
    just_after_midnight = datetime(2026, 12, 8, 0, 30, tzinfo=TZ)  # still the 7th in UTC

    JsonlEventLog(tmp_path).record(event(just_after_midnight))

    assert [p.name for p in tmp_path.iterdir()] == ["events-2026-12-08.jsonl"]


def test_two_dates_two_files_and_appends_keep_earlier_lines(tmp_path: Path) -> None:
    log = JsonlEventLog(tmp_path)
    log.record(event())
    log.record(event(kind=EventKind.RUN_DONE))
    log.record(event(DAY + timedelta(days=1)))

    assert len(lines(tmp_path / "events-2026-12-07.jsonl")) == 2
    assert len(lines(tmp_path / "events-2026-12-08.jsonl")) == 1


def test_only_event_fields_are_written(tmp_path: Path) -> None:
    JsonlEventLog(tmp_path).record(event())

    data = json.loads(lines(tmp_path / "events-2026-12-07.jsonl")[0])
    assert set(data) == set(Event.model_fields)


def test_missing_dir_is_created(tmp_path: Path) -> None:
    folder = tmp_path / "state" / EVENTS_DIR

    JsonlEventLog(folder).record(event())

    assert (folder / "events-2026-12-07.jsonl").is_file()


def test_retention_deletes_only_older_than_keep_days(tmp_path: Path) -> None:
    for name in ("events-2026-11-06.jsonl", "events-2026-11-07.jsonl", "events-garbage.jsonl"):
        (tmp_path / name).write_text("")
    (tmp_path / "notes.txt").write_text("")

    JsonlEventLog(tmp_path, keep_days=30).record(event())

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "events-2026-11-07.jsonl",
        "events-2026-12-07.jsonl",
        "events-garbage.jsonl",
        "notes.txt",
    ]


def test_retention_runs_once_per_new_date(tmp_path: Path) -> None:
    log = JsonlEventLog(tmp_path)
    log.record(event())
    old = tmp_path / "events-2026-11-01.jsonl"
    old.write_text("")

    log.record(event())
    assert old.exists()

    log.record(event(DAY + timedelta(days=1)))
    assert not old.exists()


def test_old_file_that_cannot_be_deleted_is_logged_and_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    stuck = tmp_path / "events-2026-11-01.jsonl"
    stuck.mkdir()  # unlink() fails on a directory

    with caplog.at_level(logging.WARNING):
        JsonlEventLog(tmp_path).record(event())

    assert stuck.exists()
    assert (tmp_path / "events-2026-12-07.jsonl").is_file()
    assert any("could not delete old event file" in r.getMessage() for r in caplog.records)


def test_record_raises_when_the_dir_is_unwritable(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            JsonlEventLog(tmp_path).record(event())
    finally:
        tmp_path.chmod(0o700)


# --- event_files -----------------------------------------------------------------------------


def test_event_files_since_sorted(tmp_path: Path) -> None:
    for name in (
        "events-2026-12-07.jsonl",
        "events-2026-12-05.jsonl",
        "events-2026-12-06.jsonl",
        "events-garbage.jsonl",
        "other.jsonl",
    ):
        (tmp_path / name).write_text("")

    assert [p.name for p in event_files(tmp_path)] == [
        "events-2026-12-05.jsonl",
        "events-2026-12-06.jsonl",
        "events-2026-12-07.jsonl",
    ]
    assert [p.name for p in event_files(tmp_path, since=date(2026, 12, 6))] == [
        "events-2026-12-06.jsonl",
        "events-2026-12-07.jsonl",
    ]


def test_event_files_of_a_missing_dir_is_empty(tmp_path: Path) -> None:
    assert event_files(tmp_path / "nope") == []


# --- RecordingNotifier -----------------------------------------------------------------------


def test_recording_notifier_records_then_forwards() -> None:
    sink, inner = FakeEventSink(), FakeNotifier()

    RecordingNotifier(sink, inner).notify(event())

    assert sink.events == [event()]
    assert inner.events == [event()]


def test_sink_failure_still_forwards(caplog: pytest.LogCaptureFixture) -> None:
    inner = FakeNotifier()

    with caplog.at_level(logging.ERROR):
        RecordingNotifier(FakeEventSink(fail=True), inner).notify(event())

    assert inner.events == [event()]
    assert any("event log" in r.getMessage() for r in caplog.records)


class RaisingNotifier(FakeNotifier):
    def notify(self, event: Event) -> None:
        raise RuntimeError("telegram down")


def test_inner_failure_still_recorded() -> None:
    sink = FakeEventSink()

    with pytest.raises(RuntimeError, match="telegram down"):
        RecordingNotifier(sink, RaisingNotifier()).notify(event())

    assert sink.events == [event()]


def test_unwritable_dir_does_not_raise_from_notify(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    inner = FakeNotifier()
    tmp_path.chmod(0o500)
    try:
        with caplog.at_level(logging.ERROR):
            RecordingNotifier(JsonlEventLog(tmp_path / EVENTS_DIR), inner).notify(event())
    finally:
        tmp_path.chmod(0o700)

    assert inner.events == [event()]
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_ask_approval_only_forwards() -> None:
    sink, inner = FakeEventSink(), FakeNotifier()
    task = Task(id="Agent/Tasks/x.md", title="X", body="", status=TaskStatus.PLANNED, created=DAY)
    plan = Plan(steps=[], summary="nothing", run_id="r1")

    RecordingNotifier(sink, inner).ask_approval(task, plan)

    assert sink.events == []
    assert inner.approvals == [(task, plan)]
