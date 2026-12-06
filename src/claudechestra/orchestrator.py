"""The orchestrator: task status state machine and the plan-hash approval gate.

It never runs a plan the owner did not see: on ``approved`` it reads the plan block in the note
*now*, reads the plan back from it, and runs only if the note text, the stored ``plan_sha`` and a
fresh render of that plan all hash the same. A run id recorded in ``## Result`` is never run again.
Not replaceable by modules.
"""

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path

from claudechestra.interfaces import Notifier, Planner, RunContext, Runner, Skill, TaskStore
from claudechestra.models import Event, EventKind, Plan, RunResult, Task, TaskStatus
from claudechestra.plan_render import (
    RunStatus,
    extract_plan_block,
    parse_plan_block,
    plan_sha,
    render_plan,
    render_planning_error,
    render_result,
    run_records,
)

log = logging.getLogger(__name__)

MISMATCH_MESSAGE = (
    "Plan changed after approval (or no valid plan was found); review and approve again."
)
INTERRUPTED_MESSAGE = "Run interrupted: the agent stopped mid-run. It is not re-run automatically."
NOTHING_TO_DO_MESSAGE = "Nothing to do: the plan has no steps."

_AGENT_STATUSES = frozenset({TaskStatus.PLANNED, TaskStatus.DONE, TaskStatus.FAILED})


class Orchestrator:
    """Moves one task at a time through ``new -> planned -> approved -> running -> done/failed``."""

    def __init__(
        self,
        *,
        store: TaskStore,
        planner: Planner,
        runner: Runner,
        notifier: Notifier,
        skills_provider: Callable[[], Sequence[Skill]],
        clock: Callable[[], datetime],
        new_run_id: Callable[[], str],
        checkpoint: Callable[[], None],
        output_root: Path,
    ) -> None:
        self._store = store
        self._planner = planner
        self._runner = runner
        self._notifier = notifier
        self._skills = skills_provider
        self._clock = clock
        self._new_run_id = new_run_id
        self._checkpoint = checkpoint
        self._output_root = output_root
        self._last_written: dict[str, TaskStatus] = {}
        """Last status this process wrote per task: tells owner edits from the agent's own."""
        self._reported: dict[str, TaskStatus] = {}
        """Invalid statuses already reported, so each is reported once."""
        self._failed_planning: dict[str, str] = {}
        """Fingerprint of the note when planning failed: no paid retry until it changes."""

    def handle(self, polled: Task) -> None:
        """Take the next step for a task; the note is re-read so a stale snapshot is never used."""
        task = self._store.get(polled.id)
        match task.status:
            case TaskStatus.NEW:
                self._plan(task)
            case TaskStatus.APPROVED:
                self._approve(task)
            case TaskStatus.RUNNING:
                self._running(task)
            case TaskStatus.REJECTED:
                return
            case _:
                self._check_owner_did_not_set(task)

    # --- new -> planned ---------------------------------------------------------------------

    def _plan(self, task: Task) -> None:
        if self._failed_planning.get(task.id) == _fingerprint(task):
            return
        self._emit(EventKind.TASK_PICKED_UP, task, "planning")
        run_id = self._new_run_id()
        try:
            plan = self._planner.plan(task, self._skills(), run_id)
            if plan.run_id != run_id:
                raise ValueError(f"planner returned run_id {plan.run_id!r}, expected {run_id!r}")
        except Exception as e:
            log.exception("planner failed for %s", task.id)
            self._planning_failed(task, f"{type(e).__name__}: {e}")
            return

        rendered = render_plan(plan)
        self._store.append_section(task.id, "Plan", rendered)
        self._set(task.id, TaskStatus.PLANNED, run_id=run_id, plan_sha=plan_sha(rendered))
        self._failed_planning.pop(task.id, None)
        planned = self._store.get(task.id)
        self._emit(EventKind.TASK_PLANNED, planned, f"{len(plan.steps)} steps")
        self._notifier.ask_approval(planned, plan)

    def _planning_failed(self, task: Task, error: str) -> None:
        text = render_planning_error(error)
        if task.owner_comment:
            text += "\n\n" + task.owner_comment  # keep the owner's feedback for the retry
        self._store.append_section(task.id, "Plan", text)
        self._failed_planning[task.id] = _fingerprint(self._store.get(task.id))
        self._emit(EventKind.PLANNER_ERROR, task, error)

    # --- approved -> running -> done/failed -------------------------------------------------

    def _approve(self, task: Task) -> None:
        records = run_records(self._store.read_section(task.id, "Result"))
        if task.run_id is not None and task.run_id in records:
            final = records[task.run_id]
            self._emit(
                EventKind.INVALID_TRANSITION,
                task,
                f"run {task.run_id} already finished ({final}); not running it again",
            )
            self._set(task.id, TaskStatus(final))
            return

        plan = self._approved_plan(task)
        if plan is None:
            self._store.append_section(
                task.id, "Result", render_result(message=MISMATCH_MESSAGE, records=records)
            )
            self._set(task.id, TaskStatus.PLANNED)
            self._emit(EventKind.PLAN_HASH_MISMATCH, task, MISMATCH_MESSAGE)
            return
        self._emit(EventKind.TASK_APPROVED, task, f"plan_sha {task.plan_sha}")

        if not plan.steps:
            self._finish(task, plan.run_id, "done", records, message=NOTHING_TO_DO_MESSAGE)
            return

        self._set(task.id, TaskStatus.RUNNING)
        try:
            self._checkpoint()
        except Exception:
            log.exception("checkpoint before run failed for %s; running anyway", task.id)
        self._emit(EventKind.RUN_STARTED, task, f"{len(plan.steps)} steps")

        ctx = RunContext(
            run_id=plan.run_id, task_id=task.id, output_dir=self._output_root / plan.run_id
        )
        try:
            result = self._runner.run(plan, ctx)
        except Exception as e:
            log.exception("runner failed for %s", task.id)
            self._finish(
                task,
                plan.run_id,
                "failed",
                records,
                errors=[f"runner error: {type(e).__name__}: {e}"],
            )
            return
        self._finish(task, plan.run_id, result.status, records, result=result)

    def _approved_plan(self, task: Task) -> Plan | None:
        """The plan to run, only if the note now, ``plan_sha`` and a re-render all agree."""
        block = extract_plan_block(self._store.read_section(task.id, "Plan"))
        if block is None or task.plan_sha is None or task.run_id is None:
            return None
        plan = parse_plan_block(block)
        if plan is None or plan.run_id != task.run_id:
            return None
        if not (plan_sha(block) == task.plan_sha == plan_sha(render_plan(plan))):
            return None
        return plan

    def _finish(
        self,
        task: Task,
        run_id: str | None,
        status: RunStatus,
        records: dict[str, RunStatus],
        *,
        message: str | None = None,
        errors: Sequence[str] = (),
        result: RunResult | None = None,
    ) -> None:
        if run_id is not None:
            records = {**records, run_id: status}
        all_errors = [*errors, *(result.errors if result else [])]
        text = render_result(
            message=message or f"Run `{run_id}` {status}.",
            records=records,
            outputs=result.outputs if result else (),
            errors=all_errors,
            log_path=result.log_path if result else None,
        )
        self._store.append_section(task.id, "Result", text)
        self._set(task.id, TaskStatus(status))
        kind = EventKind.RUN_DONE if status == "done" else EventKind.RUN_FAILED
        self._emit(kind, task, "; ".join([message or status, *all_errors]), run_id=run_id)

    # --- running found / statuses the owner may not set -------------------------------------

    def _running(self, task: Task) -> None:
        last = self._last_written.get(task.id)
        if last is not None and last != TaskStatus.RUNNING:
            self._report_invalid(task)
            return
        records = run_records(self._store.read_section(task.id, "Result"))
        self._finish(task, task.run_id, "failed", records, message=INTERRUPTED_MESSAGE)

    def _check_owner_did_not_set(self, task: Task) -> None:
        last = self._last_written.get(task.id)
        if task.status in _AGENT_STATUSES and last is not None and last != task.status:
            self._report_invalid(task)

    def _report_invalid(self, task: Task) -> None:
        if self._reported.get(task.id) == task.status:
            return
        self._reported[task.id] = task.status
        last = self._last_written.get(task.id)
        last_text = last.value if last is not None else "unknown"
        self._emit(
            EventKind.INVALID_TRANSITION,
            task,
            f"status {task.status.value} was not set by the agent (last: {last_text}); "
            "note left alone",
        )

    # --- helpers ----------------------------------------------------------------------------

    def _set(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        run_id: str | None = None,
        plan_sha: str | None = None,
    ) -> None:
        self._store.update(task_id, status=status, run_id=run_id, plan_sha=plan_sha)
        self._last_written[task_id] = status
        self._reported.pop(task_id, None)

    def _emit(
        self, kind: EventKind, task: Task, message: str, *, run_id: str | None = None
    ) -> None:
        self._notifier.notify(
            Event(
                ts=self._clock(),
                kind=kind,
                task_id=task.id,
                run_id=run_id or task.run_id,
                message=message,
            )
        )


def _fingerprint(task: Task) -> str:
    """What the planner reads from the note; a change means planning is worth retrying."""
    data = [task.title, task.body, task.owner_comment, task.inputs, task.skill_hint]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()
