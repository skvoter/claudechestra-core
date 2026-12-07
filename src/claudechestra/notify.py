"""``LogNotifier``: the core's default ``Notifier``, which only writes to the log."""

import logging

from claudechestra.models import Event, EventKind, Plan, Task

_PROBLEMS = frozenset(
    {
        EventKind.RUN_FAILED,
        EventKind.PLANNER_ERROR,
        EventKind.PLAN_HASH_MISMATCH,
        EventKind.INVALID_TRANSITION,
        EventKind.SYNC_CONFLICT,
        EventKind.SYNC_ERROR,
        EventKind.MODULE_DISABLED,
        EventKind.TASK_HELD,
    }
)


class LogNotifier:
    """Logs events (problems at WARNING) and approval requests."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self._log = logger or logging.getLogger("claudechestra.notify")

    def notify(self, event: Event) -> None:
        level = logging.WARNING if event.kind in _PROBLEMS else logging.INFO
        self._log.log(
            level,
            "%s task=%s run=%s: %s",
            event.kind.value,
            event.task_id,
            event.run_id,
            event.message,
        )

    def ask_approval(self, task: Task, plan: Plan) -> None:
        self._log.info(
            "approval needed: %s (%s), %d steps, plan_sha=%s",
            task.id,
            task.title,
            len(plan.steps),
            task.plan_sha,
        )
