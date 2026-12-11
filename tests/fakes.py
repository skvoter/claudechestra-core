"""Reusable in-memory fakes for core Protocols."""

import os
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import CheckContext, RunContext, Skill, SkillContext
from claudechestra.models import (
    CommandRecord,
    Event,
    EventKind,
    NoteRef,
    Plan,
    Risk,
    RunResult,
    SkillResult,
    Step,
    StepPreview,
    Task,
    TaskStatus,
)
from claudechestra.modules.loader import LoadReport, ModuleReport
from claudechestra.modules.registry import SkillRegistry
from claudechestra.process import CommandOutput
from claudechestra.vault.kb import KBPathError
from claudechestra.vault.note import (
    SectionName,
    parse_note,
    read_section,
    replace_section,
    set_fields,
)


class FakeClock:
    """A clock that starts at real now and moves only when told to.

    It starts at the real time because the archive compares it with real file mtimes.
    """

    def __init__(self) -> None:
        self.now = datetime.now().astimezone()

    def __call__(self) -> datetime:
        return self.now

    def advance(self, by: timedelta) -> None:
        self.now += by


class FakeSecretStore:
    """Dict-backed `SecretStore`."""

    def __init__(self, secrets: dict[str, str] | None = None) -> None:
        self._secrets = dict(secrets or {})

    def get(self, name: str) -> str | None:
        return self._secrets.get(name)


class FakeTaskStore:
    """`TaskStore` over in-memory note texts, using the real `vault.note` functions.

    Tests act as the owner through `text`, `set_text` and `set_status`.
    """

    def __init__(self, notes: dict[str, str] | None = None) -> None:
        self._notes = dict(notes or {})

    def text(self, task_id: str) -> str:
        return self._notes[task_id]

    def set_text(self, task_id: str, text: str) -> None:
        self._notes[task_id] = text

    def set_status(self, task_id: str, status: TaskStatus) -> None:
        self._notes[task_id] = set_fields(self._notes[task_id], status=status)

    def get(self, task_id: str) -> Task:
        return parse_note(task_id, self._notes[task_id])

    def update(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        run_id: str | None = None,
        plan_sha: str | None = None,
    ) -> None:
        self._notes[task_id] = set_fields(
            self._notes[task_id], status=status, run_id=run_id, plan_sha=plan_sha
        )

    def append_section(self, task_id: str, section: str, text: str) -> None:
        self._notes[task_id] = replace_section(self._notes[task_id], _section(section), text)

    def read_section(self, task_id: str, section: str) -> str | None:
        return read_section(self._notes[task_id], _section(section))


def _section(name: str) -> SectionName:
    if name == "Plan":
        return "Plan"
    if name == "Result":
        return "Result"
    raise ValueError(f"unknown section {name!r}")


class FakeNamer:
    """``TaskNamer`` that returns a fixed slug (or raises) and records each call."""

    def __init__(self, slug: str = "slug", *, fail: bool = False) -> None:
        self.slug = slug
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def suggest_slug(self, title: str, body: str) -> str:
        self.calls.append((title, body))
        if self.fail:
            raise RuntimeError("namer unavailable")
        return self.slug


class FakePlanner:
    """`Planner` returning a plan built by `make(task, run_id)`, or raising `error`."""

    def __init__(
        self,
        make: Callable[[Task, str], Plan] | None = None,
        error: Exception | None = None,
        journal: list[str] | None = None,
    ) -> None:
        self.make = make
        self.error = error
        self.calls: list[tuple[Task, str]] = []
        self._journal = journal if journal is not None else []

    def plan(self, task: Task, skills: Sequence[Skill], run_id: str) -> Plan:
        self.calls.append((task, run_id))
        self._journal.append("plan")
        if self.error is not None:
            raise self.error
        assert self.make is not None
        return self.make(task, run_id)


class FakeRunner:
    """`Runner` returning `result` (or raising `error`) and recording each call."""

    def __init__(
        self,
        result: RunResult | None = None,
        error: Exception | None = None,
        journal: list[str] | None = None,
        on_run: Callable[[], None] | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.on_run = on_run
        self.calls: list[tuple[Plan, RunContext]] = []
        self._journal = journal if journal is not None else []

    def run(self, plan: Plan, ctx: RunContext) -> RunResult:
        self.calls.append((plan, ctx))
        self._journal.append("run")
        if self.on_run is not None:
            self.on_run()
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return RunResult(
            status="done",
            outputs=[str(ctx.output_dir / "out.txt")],
            errors=[],
            log_path=f"Agent/Logs/{ctx.run_id}.md",
        )


# --- Runner fakes (task 010) -------------------------------------------------------------
# Fake skills live at module level so a spawned run process can import (unpickle) them.


class FakeModuleSettings(BaseModel):
    greeting: str = "hi"
    allowed: str = "/"
    """Folder ``CheckedPathSkill`` accepts paths under."""


class NameTextInputs(BaseModel):
    name: str
    text: str = ""


class SecondsInputs(BaseModel):
    seconds: float


class PathInputs(BaseModel):
    path: str


class NoInputs(BaseModel):
    pass


class _FakeSkillBase:
    description = "A fake skill for runner tests."
    risk: Risk = "read"
    inputs: type[BaseModel] = NoInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])


class WriteFileSkill(_FakeSkillBase):
    """Writes ``text`` to ``name`` in the run's output dir."""

    name = "fake.write"
    risk: Risk = "write"
    inputs: type[BaseModel] = NameTextInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, NameTextInputs)
        path = ctx.files.write_new(ctx.files.output_path(inputs.name), inputs.text)
        return SkillResult(outputs=[str(path)], message=f"wrote {inputs.name}")


class OffModuleSkill(WriteFileSkill):
    """Same as ``WriteFileSkill`` but in a disabled module."""

    name = "off.write"


class FailSkill(_FakeSkillBase):
    name = "fake.fail"

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        raise ValueError("boom")


class SleepSkill(_FakeSkillBase):
    name = "fake.sleep"
    inputs: type[BaseModel] = SecondsInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, SecondsInputs)
        time.sleep(inputs.seconds)
        return SkillResult(outputs=[], message="slept")


class NiceProbeSkill(_FakeSkillBase):
    """Writes the process priority it runs at to ``nice.txt``."""

    name = "fake.nice_probe"
    risk: Risk = "write"

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        priority = os.getpriority(os.PRIO_PROCESS, 0)
        path = ctx.files.write_new(ctx.files.output_path("nice.txt"), str(priority))
        return SkillResult(outputs=[str(path)], message="probed")


class EscapeSkill(_FakeSkillBase):
    """Tries to create a file at ``path``, wherever that is."""

    name = "fake.escape"
    risk: Risk = "write"
    inputs: type[BaseModel] = PathInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, PathInputs)
        path = ctx.files.write_new(inputs.path, "escaped")
        return SkillResult(outputs=[str(path)], message="escaped")


class KBWriteSkill(_FakeSkillBase):
    """Writes a note at ``path`` (relative to ``KB/``)."""

    name = "fake.kb_write"
    risk: Risk = "write"
    inputs: type[BaseModel] = PathInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, PathInputs)
        ctx.kb.write(inputs.path, "# Note\n")
        return SkillResult(outputs=[], message=f"noted {inputs.path}")


class ExitSkill(_FakeSkillBase):
    """Kills its own process without cleanup, like a crash."""

    name = "fake.exit"

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        os._exit(3)


class DestructiveSkill(_FakeSkillBase):
    name = "fake.destroy"
    risk: Risk = "destructive"

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        return SkillResult(outputs=[], message="destroyed")


class LogSkill(_FakeSkillBase):
    """Logs ``text`` through ``ctx.log``."""

    name = "fake.log"
    inputs: type[BaseModel] = NameTextInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, NameTextInputs)
        ctx.log.info(inputs.text)
        return SkillResult(outputs=[], message="logged")


class CommandInputs(BaseModel):
    tool: str
    args: list[str] = []
    reads: list[str] = []
    writes: list[str] = []


class CommandSkill(_FakeSkillBase):
    """Runs ``tool`` through ``ctx.commands`` and reports its exit code."""

    name = "fake.command"
    inputs: type[BaseModel] = CommandInputs

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, CommandInputs)
        result = ctx.commands.run(
            inputs.tool, inputs.args, reads=inputs.reads, writes=inputs.writes
        )
        return SkillResult(outputs=[], message=f"exit {result.exit_code}")


class CheckedInputs(BaseModel):
    path: str
    profile: str = "default"


class CheckedPathSkill(_FakeSkillBase):
    """A ``CheckedSkill``: refuses a path outside ``settings.allowed``, a missing path and a
    profile with no note under ``KB/fake/profiles/``."""

    name = "fake.checked"
    inputs: type[BaseModel] = CheckedInputs

    def check(self, inputs: BaseModel, ctx: CheckContext) -> None:
        assert isinstance(inputs, CheckedInputs)
        allowed = getattr(ctx.settings, "allowed", None)
        if allowed is None or not Path(inputs.path).is_relative_to(allowed):
            raise ValueError(f"{inputs.path} is not under {allowed}")
        if not ctx.exists(inputs.path):
            raise ValueError(f"{inputs.path} does not exist")
        try:
            ctx.kb.read(f"fake/profiles/{inputs.profile}.md")
        except FileNotFoundError:
            known = ", ".join(n.title for n in ctx.kb.list_notes("fake/profiles")) or "none"
            raise ValueError(f"no profile {inputs.profile!r}; profiles: {known}") from None

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, CheckedInputs)
        return SkillResult(outputs=[], message=f"checked {inputs.path}")


class BrokenCheckSkill(_FakeSkillBase):
    """A ``CheckedSkill`` whose ``check`` crashes."""

    name = "fake.broken_check"

    def check(self, inputs: BaseModel, ctx: CheckContext) -> None:
        raise RuntimeError("check exploded")

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        return SkillResult(outputs=[], message="ran")


class FetchSkill(_FakeSkillBase):
    """A skill whose module declares network hosts for it (``FETCH_HOSTS``); fetches nothing."""

    name = "fake.fetch"

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        return SkillResult(outputs=[], message="fetched")


FETCH_HOSTS = ("example.com", "cdn.example.net")


FAKE_RUNNER_SKILLS: tuple[Skill, ...] = (
    WriteFileSkill(),
    FailSkill(),
    SleepSkill(),
    NiceProbeSkill(),
    EscapeSkill(),
    KBWriteSkill(),
    ExitSkill(),
    DestructiveSkill(),
    LogSkill(),
    CommandSkill(),
    CheckedPathSkill(),
    BrokenCheckSkill(),
    FetchSkill(),
)


def fake_skill_registry() -> SkillRegistry:
    """A real registry: module ``fake`` enabled with the fake skills, module ``off`` disabled."""
    return SkillRegistry(
        LoadReport(
            modules=(
                ModuleReport(
                    "fake",
                    "0.1.0",
                    "enabled",
                    (),
                    FAKE_RUNNER_SKILLS,
                    FakeModuleSettings(),
                    network={"fake.fetch": FETCH_HOSTS},
                ),
                ModuleReport(
                    "off", "0.1.0", "disabled", (), (OffModuleSkill(),), FakeModuleSettings()
                ),
            )
        )
    )


def fake_step(
    skill: Skill, risk: Risk | None = None, network: Sequence[str] = (), **inputs: object
) -> Step:
    """A plan step for ``skill``, copying its risk unless ``risk`` is given."""
    return Step(
        skill=skill.name,
        inputs=dict(inputs),
        outputs=[],
        commands=[],
        risk=skill.risk if risk is None else risk,
        network=list(network),
    )


class FakeRunLog:
    """In-memory ``RunLog``: one entry per call, in order."""

    def __init__(self, ctx: RunContext) -> None:
        self.path = f"Agent/Logs/{ctx.run_id}.md"
        self.entries: list[str] = []
        self.steps: list[Step] = []
        self.result: RunResult | None = None

    def begin(self, plan: Plan, ctx: RunContext) -> None:
        self.entries.append(f"begin {ctx.run_id}")

    def step(self, index: int, step: Step) -> None:
        self.steps.append(step)
        self.entries.append(f"step {index + 1} {step.skill}")

    def line(self, text: str) -> None:
        self.entries.append(text)

    def command(self, record: CommandRecord) -> None:
        argv = " ".join([record.tool, *record.argv])
        suffix = " timed out" if record.timed_out else ""
        self.entries.append(f"$ {argv} -> {record.exit_code}{suffix}")

    def finish(self, result: RunResult) -> None:
        self.result = result
        self.entries.append(f"finish {result.status}")

    def text(self) -> str:
        return "\n".join(self.entries)


class FakeRunLogs:
    """``run_log_factory`` that keeps every ``FakeRunLog`` it made."""

    def __init__(self) -> None:
        self.logs: list[FakeRunLog] = []

    def __call__(self, ctx: RunContext) -> FakeRunLog:
        log = FakeRunLog(ctx)
        self.logs.append(log)
        return log


class FakeNotifier:
    """`Notifier` recording events and approval requests."""

    def __init__(self) -> None:
        self.events: list[Event] = []
        self.approvals: list[tuple[Task, Plan]] = []

    def notify(self, event: Event) -> None:
        self.events.append(event)

    def ask_approval(self, task: Task, plan: Plan) -> None:
        self.approvals.append((task, plan))

    def kinds(self) -> list[EventKind]:
        return [e.kind for e in self.events]


class FakeEventSink:
    """`EventSink` keeping events in a list; ``fail=True`` makes ``record`` raise."""

    def __init__(self, *, fail: bool = False) -> None:
        self.events: list[Event] = []
        self.fail = fail

    def record(self, event: Event) -> None:
        if self.fail:
            raise OSError("disk full")
        self.events.append(event)


# --- Planner: Messages API client ---------------------------------------------------------------

from typing import Any  # noqa: E402

from anthropic.types.beta import BetaMessage  # noqa: E402


class FakeMessagesClient:
    """`MessagesClient` returning queued responses in order and recording each request.

    A queued exception is raised instead of returned.
    """

    def __init__(self, *responses: BetaMessage | Exception) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def create(self, **request: Any) -> BetaMessage:
        self.requests.append(request)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeKnowledgeReader:
    """In-memory `KnowledgeReader`: notes by KB-relative path; records every call.

    It has no ``write``, so anything holding it cannot change notes. ``search`` matches a
    path when every query term is in its text and every tag is in its ``#tags``.
    """

    def __init__(self, notes: dict[str, str] | None = None) -> None:
        self.notes = dict(notes or {})
        self.calls: list[tuple[str, object]] = []

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        self.calls.append(("search", (query, scope, tuple(tags))))
        if any("." in t for t in tags):
            raise ValueError(f"invalid tag {tags[0]!r}")
        terms = query.lower().split()
        return [
            NoteRef(path=p, title=p.rsplit("/", 1)[-1].removesuffix(".md"), tags=tuple(tags))
            for p, text in sorted(self.notes.items())
            if (scope is None or p.startswith(f"{scope}/"))
            and all(t in text.lower() for t in terms)
            and all(f"#{t}" in text for t in tags)
        ]

    def read(self, path: str) -> str:
        self.calls.append(("read", path))
        if path.startswith(".."):
            raise KBPathError(f"path is outside KB/: {path!r}")
        try:
            return self.notes[path]
        except KeyError:
            raise FileNotFoundError(path) from None

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        self.calls.append(("list_notes", scope))
        return [
            NoteRef(path=p, title=p.rsplit("/", 1)[-1].removesuffix(".md"))
            for p in sorted(self.notes)
            if scope is None or p.startswith(f"{scope}/")
        ]


class FakeCommandRunner:
    """`CommandRunner` that records each argv and answers from a script, in order."""

    def __init__(self, *outputs: CommandOutput) -> None:
        self.calls: list[list[str]] = []
        self._outputs = list(outputs)

    def run(self, argv: Sequence[str]) -> CommandOutput:
        self.calls.append(list(argv))
        return self._outputs.pop(0)
