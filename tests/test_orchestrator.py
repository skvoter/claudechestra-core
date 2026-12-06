"""Orchestrator state machine and plan-hash approval gate, driven with in-memory fakes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from claudechestra.models import EventKind, Plan, RunResult, Step, Task, TaskStatus
from claudechestra.orchestrator import Orchestrator
from claudechestra.plan_render import plan_sha
from claudechestra.vault.note import PLAN_END, PLAN_START, read_section
from tests.fakes import FakeNotifier, FakePlanner, FakeRunner, FakeTaskStore

TASK = "Agent/Tasks/master.md"
NOTE = """---
status: new
created: 2026-12-05T21:10
run_id:
plan_sha:
---
# Master beat_042

Master to -14 LUFS.

## Plan
<!-- agent writes here; status -> planned -->

## Result
<!-- agent writes outputs, links, errors -->
"""
OUTPUT_ROOT = Path("/out")


def one_step(task: Task, run_id: str) -> Plan:
    return Plan(
        steps=[
            Step(
                skill="audio.master_track",
                inputs={"source": "~/Music/beat_042.wav"},
                outputs=[f"/out/{run_id}/beat_042.wav"],
                commands=["ffmpeg -i beat_042.wav out.wav"],
                risk="write",
            )
        ],
        summary="Master the track.",
        run_id=run_id,
    )


def no_steps(task: Task, run_id: str) -> Plan:
    return Plan(steps=[], summary="No skill can do this.", run_id=run_id)


@dataclass
class World:
    store: FakeTaskStore
    planner: FakePlanner
    runner: FakeRunner
    notifier: FakeNotifier
    journal: list[str]
    run_ids: list[str] = field(default_factory=lambda: ["20261205-2110-aaaa", "20261205-2111-bbbb"])
    checkpoint_error: Exception | None = None
    statuses_at_checkpoint: list[TaskStatus] = field(default_factory=list)

    def checkpoint(self) -> None:
        self.journal.append("checkpoint")
        self.statuses_at_checkpoint.append(self.store.get(TASK).status)
        if self.checkpoint_error is not None:
            raise self.checkpoint_error

    def next_run_id(self) -> str:
        return self.run_ids.pop(0)

    def orchestrator(self) -> Orchestrator:
        """A fresh instance, as after a daemon restart."""
        return Orchestrator(
            store=self.store,
            planner=self.planner,
            runner=self.runner,
            notifier=self.notifier,
            skills_provider=lambda: [],
            clock=lambda: datetime(2026, 12, 5, 21, 10),
            new_run_id=self.next_run_id,
            checkpoint=self.checkpoint,
            output_root=OUTPUT_ROOT,
        )

    def task(self) -> Task:
        return self.store.get(TASK)

    def plan_text(self) -> str:
        text = read_section(self.store.text(TASK), "Plan")
        assert text is not None
        return text

    def result_text(self) -> str:
        return read_section(self.store.text(TASK), "Result") or ""

    def edit(self, change: Callable[[str], str]) -> None:
        self.store.set_text(TASK, change(self.store.text(TASK)))


def world(
    make: Callable[[Task, str], Plan] = one_step,
    planner_error: Exception | None = None,
    runner_result: RunResult | None = None,
    runner_error: Exception | None = None,
) -> World:
    journal: list[str] = []
    return World(
        store=FakeTaskStore({TASK: NOTE}),
        planner=FakePlanner(make, planner_error, journal),
        runner=FakeRunner(runner_result, runner_error, journal),
        notifier=FakeNotifier(),
        journal=journal,
    )


def plan_and_approve(w: World, orch: Orchestrator) -> None:
    orch.handle(w.task())
    assert w.task().status == TaskStatus.PLANNED
    w.store.set_status(TASK, TaskStatus.APPROVED)


# --- happy path -----------------------------------------------------------------------------


def test_happy_path_new_to_done() -> None:
    w = world()
    orch = w.orchestrator()

    orch.handle(w.task())
    task = w.task()
    assert task.status == TaskStatus.PLANNED
    assert task.run_id == "20261205-2110-aaaa"
    assert task.plan_sha is not None
    assert PLAN_START in w.plan_text()
    assert "ffmpeg -i beat_042.wav out.wav" in w.plan_text()
    assert len(w.notifier.approvals) == 1
    assert EventKind.TASK_PLANNED in w.notifier.kinds()
    assert w.runner.calls == []

    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())

    assert w.task().status == TaskStatus.DONE
    assert w.journal == ["plan", "checkpoint", "run"]
    assert w.statuses_at_checkpoint == [TaskStatus.RUNNING]
    ((plan, ctx),) = w.runner.calls
    assert plan == one_step(task, "20261205-2110-aaaa")
    assert ctx.run_id == "20261205-2110-aaaa"
    assert ctx.task_id == TASK
    assert ctx.output_dir == OUTPUT_ROOT / "20261205-2110-aaaa"
    result = w.result_text()
    assert "/out/20261205-2110-aaaa/out.txt" in result
    assert "Agent/Logs/20261205-2110-aaaa.md" in result
    assert EventKind.RUN_STARTED in w.notifier.kinds()
    assert w.notifier.kinds()[-1] == EventKind.RUN_DONE


def test_owner_text_outside_the_plan_section_is_kept() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    text = w.store.text(TASK)
    assert "# Master beat_042\n\nMaster to -14 LUFS.\n" in text
    assert "created: 2026-12-05T21:10" in text


# --- plan-hash gate: never run a plan the owner did not see -----------------------------------


def assert_back_to_planned_without_running(w: World) -> None:
    assert w.task().status == TaskStatus.PLANNED
    assert w.runner.calls == []
    assert "checkpoint" not in w.journal
    assert "approve again" in w.result_text()
    assert EventKind.PLAN_HASH_MISMATCH in w.notifier.kinds()


def test_gate_edited_plan_after_approval_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: t.replace("ffmpeg -i beat_042.wav", "ffmpeg -y -i beat_042.wav"))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_gate_edited_hidden_plan_data_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    data_line = next(line for line in w.plan_text().splitlines() if "plan:data" in line)
    assert data_line.count("ffmpeg -i beat_042.wav out.wav") == 1
    w.edit(lambda t: t.replace(data_line, data_line.replace("out.wav", "/etc/passwd")))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_gate_plan_sha_field_edited_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    sha = w.task().plan_sha
    assert sha is not None
    w.edit(lambda t: t.replace(f"plan_sha: {sha}", "plan_sha: 0000000000000000"))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_gate_missing_plan_block_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: t.replace(PLAN_END, ""))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_gate_duplicated_plan_block_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    block = w.plan_text().strip()
    w.edit(lambda t: t.replace(block, block + "\n\n" + block))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_gate_approved_without_plan_never_runs() -> None:
    w = world()
    w.store.set_status(TASK, TaskStatus.APPROVED)
    w.orchestrator().handle(w.task())
    assert_back_to_planned_without_running(w)
    assert w.planner.calls == []


def test_gate_uses_note_text_now_not_the_polled_task() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    polled = w.task()
    w.edit(lambda t: t.replace("out.wav", "elsewhere.wav", 1))
    orch.handle(polled)
    assert_back_to_planned_without_running(w)


def test_gate_tolerates_phone_whitespace() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: "\r\n".join(line + "  " for line in t.split("\n")))
    orch.handle(w.task())
    assert w.task().status == TaskStatus.DONE
    assert len(w.runner.calls) == 1


def test_owner_feedback_outside_markers_does_not_trip_gate() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: t.replace(PLAN_END, PLAN_END + "\nLooks good to me.", 1))
    orch.handle(w.task())
    assert w.task().status == TaskStatus.DONE


def test_mismatch_then_reapproval_runs_the_plan() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: t.replace("Master the track.", "Master the track!"))
    orch.handle(w.task())
    assert w.task().status == TaskStatus.PLANNED
    # owner restores the plan and approves again
    w.edit(lambda t: t.replace("Master the track!", "Master the track."))
    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())
    assert w.task().status == TaskStatus.DONE


# --- run outcomes ---------------------------------------------------------------------------


def test_runner_failure_sets_failed_with_errors() -> None:
    w = world(
        runner_result=RunResult(
            status="failed", outputs=[], errors=["ffmpeg exited 1"], log_path="Agent/Logs/x.md"
        )
    )
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    assert w.task().status == TaskStatus.FAILED
    assert "ffmpeg exited 1" in w.result_text()
    assert w.notifier.kinds()[-1] == EventKind.RUN_FAILED


def test_runner_exception_sets_failed() -> None:
    w = world(runner_error=RuntimeError("boom"))
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    assert w.task().status == TaskStatus.FAILED
    assert "boom" in w.result_text()
    assert w.notifier.kinds()[-1] == EventKind.RUN_FAILED


def test_checkpoint_failure_still_runs() -> None:
    w = world()
    w.checkpoint_error = RuntimeError("push rejected")
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    assert w.task().status == TaskStatus.DONE
    assert w.journal == ["plan", "checkpoint", "run"]


def test_empty_plan_approved_is_done_nothing_to_do() -> None:
    w = world(make=no_steps)
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    assert "nothing will run" in w.plan_text().lower()
    orch.handle(w.task())
    assert w.task().status == TaskStatus.DONE
    assert "nothing to do" in w.result_text().lower()
    assert w.runner.calls == []


# --- planning -------------------------------------------------------------------------------


def test_planner_failure_keeps_new_and_does_not_crash() -> None:
    w = world(planner_error=RuntimeError("API overloaded"))
    orch = w.orchestrator()
    orch.handle(w.task())

    task = w.task()
    assert task.status == TaskStatus.NEW
    assert task.plan_sha is None
    assert task.owner_comment is None  # the error is not read back as feedback
    assert "API overloaded" in w.plan_text()
    assert EventKind.PLANNER_ERROR in w.notifier.kinds()

    orch.handle(w.task())
    assert len(w.planner.calls) == 1  # unchanged note: no paid retry

    w.edit(lambda t: t.replace(PLAN_END, PLAN_END + "\nPlease try again.", 1))
    w.planner.error = None
    orch.handle(w.task())
    assert len(w.planner.calls) == 2
    assert w.task().status == TaskStatus.PLANNED


def test_planner_wrong_run_id_is_planner_error() -> None:
    w = world(make=lambda task, run_id: one_step(task, "other-run"))
    w.orchestrator().handle(w.task())
    assert w.task().status == TaskStatus.NEW
    assert EventKind.PLANNER_ERROR in w.notifier.kinds()


def test_replan_allocates_new_run_id_and_reads_feedback() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    first = w.task().run_id
    w.edit(lambda t: t.replace(PLAN_END, PLAN_END + "\nUse -16 LUFS instead.", 1))
    w.store.set_status(TASK, TaskStatus.NEW)
    orch.handle(w.task())
    assert w.planner.calls[1][0].owner_comment == "Use -16 LUFS instead."
    assert w.task().status == TaskStatus.PLANNED
    assert w.task().run_id != first


# --- other statuses -------------------------------------------------------------------------


def test_rejected_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.REJECTED)
    before = w.store.text(TASK)
    orch.handle(w.task())
    assert w.store.text(TASK) == before
    assert w.runner.calls == []


def test_owner_set_running_is_ignored_and_logged() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.RUNNING)
    before = w.store.text(TASK)
    orch.handle(w.task())
    assert w.store.text(TASK) == before
    assert w.runner.calls == []
    assert w.notifier.kinds()[-1] == EventKind.INVALID_TRANSITION


def test_owner_set_done_is_logged_and_left_alone() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.DONE)
    before = w.store.text(TASK)
    orch.handle(w.task())
    assert w.store.text(TASK) == before
    assert w.notifier.kinds()[-1] == EventKind.INVALID_TRANSITION


def test_unchanged_agent_status_is_quiet() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    count = len(w.notifier.events)
    orch.handle(w.task())  # still planned, as the agent wrote it
    assert len(w.notifier.events) == count


def test_running_at_startup_is_marked_interrupted() -> None:
    w = world()
    plan_and_approve(w, w.orchestrator())
    w.store.set_status(TASK, TaskStatus.RUNNING)  # as if the daemon died mid-run
    w.orchestrator().handle(w.task())
    assert w.task().status == TaskStatus.FAILED
    assert "interrupted" in w.result_text()
    assert w.runner.calls == []


# --- durable refusal of re-runs ----------------------------------------------------------------


def test_reapproval_after_done_is_refused() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())
    assert len(w.runner.calls) == 1
    assert w.task().status == TaskStatus.DONE
    assert w.notifier.kinds()[-1] == EventKind.INVALID_TRANSITION


def test_reapproval_after_failed_is_refused() -> None:
    w = world(runner_error=RuntimeError("boom"))
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())
    assert len(w.runner.calls) == 1
    assert w.task().status == TaskStatus.FAILED


def test_reapproval_refused_after_restart() -> None:
    w = world()
    plan_and_approve(w, w.orchestrator())
    w.orchestrator().handle(w.task())
    assert w.task().status == TaskStatus.DONE

    w.store.set_status(TASK, TaskStatus.APPROVED)
    fresh = w.orchestrator()  # no in-memory history
    fresh.handle(w.task())
    assert len(w.runner.calls) == 1
    assert w.task().status == TaskStatus.DONE
    assert w.notifier.kinds()[-1] == EventKind.INVALID_TRANSITION


def test_reapproval_after_interrupted_is_refused() -> None:
    w = world()
    plan_and_approve(w, w.orchestrator())
    w.store.set_status(TASK, TaskStatus.RUNNING)
    w.orchestrator().handle(w.task())
    assert w.task().status == TaskStatus.FAILED
    w.store.set_status(TASK, TaskStatus.APPROVED)
    w.orchestrator().handle(w.task())
    assert w.runner.calls == []
    assert w.task().status == TaskStatus.FAILED


def test_reapproval_after_mismatch_edit_is_still_refused() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    # owner edits the plan and approves again: the run record wins, the Result is kept
    w.edit(lambda t: t.replace("Master the track.", "Master it again."))
    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())
    orch.handle(w.task())
    assert len(w.runner.calls) == 1
    assert "20261205-2110-aaaa" in w.result_text()


def test_new_run_after_replan_is_allowed() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.NEW)
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.APPROVED)
    orch.handle(w.task())
    assert len(w.runner.calls) == 2
    assert w.task().status == TaskStatus.DONE


def test_plan_sha_matches_rendered_section() -> None:
    w = world()
    w.orchestrator().handle(w.task())
    assert w.task().plan_sha == plan_sha(w.plan_text())


def test_gate_run_id_field_edited_never_runs() -> None:
    w = world()
    orch = w.orchestrator()
    plan_and_approve(w, orch)
    w.edit(lambda t: t.replace("run_id: 20261205-2110-aaaa", "run_id: 20261205-2110-zzzz"))
    orch.handle(w.task())
    assert_back_to_planned_without_running(w)


def test_planner_failure_on_replan_keeps_owner_feedback() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    w.edit(lambda t: t.replace(PLAN_END, PLAN_END + "\nUse -16 LUFS instead.", 1))
    w.store.set_status(TASK, TaskStatus.NEW)
    w.planner.error = RuntimeError("API overloaded")
    orch.handle(w.task())
    assert w.task().owner_comment == "Use -16 LUFS instead."
    assert "API overloaded" in w.plan_text()


def test_invalid_status_is_reported_once() -> None:
    w = world()
    orch = w.orchestrator()
    orch.handle(w.task())
    w.store.set_status(TASK, TaskStatus.RUNNING)
    orch.handle(w.task())
    orch.handle(w.task())
    assert w.notifier.kinds().count(EventKind.INVALID_TRANSITION) == 1
