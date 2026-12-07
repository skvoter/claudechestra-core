import logging
from datetime import datetime

import pytest

from claudechestra.models import Event, EventKind, Plan, Task, TaskStatus
from claudechestra.notify import LogNotifier


def event(kind: EventKind) -> Event:
    return Event(
        ts=datetime(2026, 12, 5, 21, 10),
        kind=kind,
        task_id="Agent/Tasks/a.md",
        run_id="r1",
        message="hello",
    )


def test_notify_logs_info_for_normal_events(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="claudechestra.notify")
    LogNotifier().notify(event(EventKind.RUN_DONE))
    (record,) = caplog.records
    assert record.levelno == logging.INFO
    assert "run_done" in record.getMessage()
    assert "Agent/Tasks/a.md" in record.getMessage()
    assert "hello" in record.getMessage()


@pytest.mark.parametrize(
    "kind",
    [
        EventKind.RUN_FAILED,
        EventKind.PLANNER_ERROR,
        EventKind.PLAN_HASH_MISMATCH,
        EventKind.INVALID_TRANSITION,
        EventKind.TASK_HELD,
    ],
)
def test_notify_logs_warning_for_problems(
    kind: EventKind, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="claudechestra.notify")
    LogNotifier().notify(event(kind))
    assert caplog.records[0].levelno == logging.WARNING


def test_ask_approval_logs_task_and_plan(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test.notify")
    caplog.set_level(logging.INFO, logger="test.notify")
    task = Task(
        id="Agent/Tasks/a.md",
        title="Master it",
        body="b",
        status=TaskStatus.PLANNED,
        created=datetime(2026, 12, 5),
        plan_sha="0123456789abcdef",
    )
    LogNotifier(logger).ask_approval(task, Plan(steps=[], summary="s", run_id="r1"))
    message = caplog.records[0].getMessage()
    assert "Agent/Tasks/a.md" in message
    assert "Master it" in message
    assert "0 steps" in message
    assert "0123456789abcdef" in message
