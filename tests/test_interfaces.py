"""Minimal fakes typed against the core protocols: mypy checks they conform."""

import logging
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

import pytest
from pydantic import BaseModel, ValidationError

from claudechestra.interfaces import (
    Commands,
    Files,
    KnowledgeBase,
    Planner,
    RunContext,
    Skill,
    SkillContext,
)
from claudechestra.models import (
    CommandResult,
    NoteRef,
    Plan,
    Risk,
    SkillResult,
    Step,
    StepPreview,
    Task,
    TaskStatus,
)

RUN_ID = "20261205-2110-a3f9"


class EchoInputs(BaseModel):
    text: str


class EchoSkill:
    name = "test.echo"
    description = "Write the given text to a file."
    risk: Risk = "write"
    inputs: type[BaseModel] = EchoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[str(output_dir / "echo.txt")], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, EchoInputs)
        ctx.log.info("echo %s", inputs.text)
        return SkillResult(outputs=["echo.txt"], message=inputs.text)


class OneStepPlanner:
    def plan(self, task: Task, skills: Sequence[Skill], run_id: str) -> Plan:
        skill = skills[0]
        inputs = skill.inputs.model_validate({"text": task.body})
        preview = skill.preview(inputs, Path("/out") / run_id)
        step = Step(
            skill=skill.name,
            inputs=inputs.model_dump(),
            outputs=preview.outputs,
            commands=preview.commands,
            risk=skill.risk,
        )
        return Plan(steps=[step], summary=task.title, run_id=run_id)


class UnusedFiles:
    def read_bytes(self, path: str | Path) -> bytes:
        raise NotImplementedError

    def read_text(self, path: str | Path) -> str:
        raise NotImplementedError

    def open_read(self, path: str | Path) -> BinaryIO:
        raise NotImplementedError

    def write_new(self, path: str | Path, data: bytes | str) -> Path:
        raise NotImplementedError

    def output_path(self, name: str) -> Path:
        raise NotImplementedError

    def make_dir(self, path: str | Path) -> Path:
        raise NotImplementedError

    def move(self, src: str | Path, dst_dir: str | Path) -> Path:
        raise NotImplementedError

    def exists(self, path: str | Path) -> bool:
        raise NotImplementedError

    def list_dir(self, path: str | Path) -> list[Path]:
        raise NotImplementedError


class UnusedCommands:
    def run(
        self,
        tool: str,
        args: Sequence[str | Path],
        *,
        reads: Sequence[str | Path] = (),
        writes: Sequence[str | Path] = (),
    ) -> CommandResult:
        raise NotImplementedError


class EmptyKnowledgeBase:
    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        return []

    def read(self, path: str) -> str:
        raise FileNotFoundError(path)

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        return []

    def write(self, path: str, text: str) -> None:
        raise NotImplementedError


class EmptySettings(BaseModel):
    pass


class FakeSkillContext:
    def __init__(self) -> None:
        self.settings: BaseModel = EmptySettings()
        self.files: Files = UnusedFiles()
        self.kb: KnowledgeBase = EmptyKnowledgeBase()
        self.log = logging.getLogger("test.echo")
        self.commands: Commands = UnusedCommands()


def make_task() -> Task:
    return Task(
        id="Agent/Tasks/echo.md",
        title="Echo hello",
        body="hello",
        status=TaskStatus.NEW,
        created=datetime(2026, 12, 5, 21, 10),
    )


def test_planner_fills_step_from_skill_preview() -> None:
    skill: Skill = EchoSkill()
    planner: Planner = OneStepPlanner()

    plan = planner.plan(make_task(), [skill], RUN_ID)

    assert plan.run_id == RUN_ID
    assert plan.steps[0].skill == "test.echo"
    assert plan.steps[0].inputs == {"text": "hello"}
    assert plan.steps[0].outputs == [f"/out/{RUN_ID}/echo.txt"]
    assert plan.steps[0].risk == "write"


def test_skill_runs_with_context() -> None:
    skill: Skill = EchoSkill()
    ctx: SkillContext = FakeSkillContext()

    result = skill.run(ctx, EchoInputs(text="hi"))

    assert result == SkillResult(outputs=["echo.txt"], message="hi")
    assert ctx.kb.search("anything") == []


def test_run_context_is_frozen(tmp_path: Path) -> None:
    ctx = RunContext(run_id=RUN_ID, task_id="Agent/Tasks/echo.md", output_dir=tmp_path)

    assert ctx.output_dir == tmp_path
    with pytest.raises(ValidationError):
        ctx.run_id = "other"  # type: ignore[misc]


def test_orchestrator_fakes_conform_to_protocols() -> None:
    from claudechestra.interfaces import Notifier, Runner, TaskStore
    from tests.fakes import FakeNotifier, FakePlanner, FakeRunner, FakeTaskStore

    store: TaskStore = FakeTaskStore()
    planner: Planner = FakePlanner()
    runner: Runner = FakeRunner()
    notifier: Notifier = FakeNotifier()
    assert all(x is not None for x in (store, planner, runner, notifier))


def test_fake_namer_conforms_and_records_calls() -> None:
    from claudechestra.interfaces import TaskNamer
    from tests.fakes import FakeNamer

    namer: TaskNamer = FakeNamer("skills-and-intro")

    assert namer.suggest_slug("Title", "body") == "skills-and-intro"
    assert isinstance(namer, FakeNamer)
    assert namer.calls == [("Title", "body")]
    with pytest.raises(RuntimeError):
        FakeNamer(fail=True).suggest_slug("t", "b")
