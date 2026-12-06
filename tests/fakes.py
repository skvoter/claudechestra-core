"""Reusable in-memory fakes for core Protocols."""

from collections.abc import Callable, Sequence

from claudechestra.interfaces import RunContext, Skill
from claudechestra.models import Event, EventKind, Plan, RunResult, Task, TaskStatus
from claudechestra.vault.note import (
    SectionName,
    parse_note,
    read_section,
    replace_section,
    set_fields,
)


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
