"""Core interfaces as Protocols, plus the context types runners and skills receive."""

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from claudechestra.models import (
    CommandRecord,
    CommandResult,
    Event,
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


class RunContext(BaseModel):
    """What a runner needs to execute one approved plan."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    task_id: str
    output_dir: Path


class TaskSource(Protocol):
    """Finds tasks whose status needs action."""

    def poll(self) -> list[Task]:
        """Return the tasks the orchestrator should handle now."""
        ...


class TaskStore(Protocol):
    """Reads and writes task notes."""

    def get(self, task_id: str) -> Task:
        """Read a task note."""
        ...

    def update(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        run_id: str | None = None,
        plan_sha: str | None = None,
    ) -> None:
        """Set the given frontmatter fields; ``None`` leaves a field unchanged."""
        ...

    def append_section(self, task_id: str, section: str, text: str) -> None:
        """Write text under a section of the note (``Plan`` or ``Result``)."""
        ...

    def read_section(self, task_id: str, section: str) -> str | None:
        """Return the text under a section as it is in the note now, or ``None`` if absent."""
        ...


class KnowledgeReader(Protocol):
    """Searches and reads knowledge-base notes; no writes (the planner's view of the KB)."""

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        """Find notes matching a query and having all ``tags``, optionally within a folder."""
        ...

    def read(self, path: str) -> str:
        """Return a note's text."""
        ...

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        """Every note under ``scope`` (all of ``KB/`` when ``None``), sorted by path, no cap."""
        ...


class KnowledgeBase(KnowledgeReader, Protocol):
    """Searches, reads and writes knowledge-base notes."""

    def write(self, path: str, text: str) -> None:
        """Write a note."""
        ...


class Files(Protocol):
    """Path-jailed file access for skills: no delete, no overwrite."""

    def read_bytes(self, path: str | Path) -> bytes:
        """Read a file inside the read roots."""
        ...

    def read_text(self, path: str | Path) -> str:
        """Read a text file inside the read roots."""
        ...

    def open_read(self, path: str | Path) -> BinaryIO:
        """Open a file inside the read roots for binary reading."""
        ...

    def write_new(self, path: str | Path, data: bytes | str) -> Path:
        """Create a new file; fails if it exists or is outside the allowed places."""
        ...

    def output_path(self, name: str) -> Path:
        """Return a path for ``name`` inside the run's output dir."""
        ...

    def make_dir(self, path: str | Path) -> Path:
        """Create a directory and record it as created by this run."""
        ...

    def move(self, src: str | Path, dst_dir: str | Path) -> Path:
        """Move a file into a directory created by this run."""
        ...

    def exists(self, path: str | Path) -> bool:
        """Tell whether a path inside the read roots exists."""
        ...

    def list_dir(self, path: str | Path) -> list[Path]:
        """List a directory inside the read roots."""
        ...


class Commands(Protocol):
    """Runs external tools with logging, timeout and path checks; never a shell."""

    def run(
        self,
        tool: str,
        args: Sequence[str | Path],
        *,
        reads: Sequence[str | Path] = (),
        writes: Sequence[str | Path] = (),
    ) -> CommandResult:
        """Run ``tool`` with ``args``; ``reads``/``writes`` declare file arguments."""
        ...


class SkillContext(Protocol):
    """Everything a skill may use; no vault path, secrets or shell."""

    @property
    def settings(self) -> BaseModel:
        """The module's settings."""
        ...

    @property
    def files(self) -> Files:
        """Path-jailed file API."""
        ...

    @property
    def kb(self) -> KnowledgeBase:
        """The knowledge base."""
        ...

    @property
    def log(self) -> logging.Logger:
        """Logger for the run log."""
        ...

    @property
    def commands(self) -> Commands:
        """Helper for running external tools."""
        ...


class Skill(Protocol):
    """One capability a module offers to the planner."""

    name: str
    """Unique, prefixed by module id, e.g. ``audio.master_track``."""
    description: str
    """What the planner reads."""
    risk: Risk
    inputs: type[BaseModel]
    """Input schema; also the Claude tool schema."""

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        """Return the outputs and commands a run with these inputs would produce."""
        ...

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        """Execute the skill."""
        ...


class CheckContext(Protocol):
    """What a skill's ``check`` may use: settings, a read-only KB and a jailed ``exists``.

    No file contents, no commands, no writes.
    """

    @property
    def settings(self) -> BaseModel:
        """The module's validated settings."""
        ...

    @property
    def kb(self) -> KnowledgeReader:
        """The knowledge base, read-only."""
        ...

    def exists(self, path: str | Path) -> bool:
        """True only for an existing file or folder inside the read roots; never raises."""
        ...


@runtime_checkable
class CheckedSkill(Skill, Protocol):
    """A skill that can refuse a step before it runs (optional; task 043).

    ``check`` is called by the planner after the inputs validate and before ``preview``, and
    again by the runner before anything runs. It raises ``ValueError`` with a message written
    for the planner and the owner; returning means the step may run.
    """

    def check(self, inputs: BaseModel, ctx: CheckContext) -> None:
        """Raise ``ValueError`` if a step with these inputs is sure to fail."""
        ...


class TaskNamer(Protocol):
    """Suggests a short slug for a new task note's file name.

    The reply is untrusted: the task store cleans it (``ids.slugify``) and falls back to a slug
    of its own when this raises or gives nothing usable.
    """

    def suggest_slug(self, title: str, body: str) -> str:
        """A few words naming the request in ``title`` / ``body``."""
        ...


class Planner(Protocol):
    """Turns a task and the available skills into a plan."""

    def plan(self, task: Task, skills: Sequence[Skill], run_id: str) -> Plan:
        """Propose steps for ``task``; ``run_id`` is allocated by the orchestrator."""
        ...


class Runner(Protocol):
    """Executes an approved plan under the safety limits."""

    def run(self, plan: Plan, ctx: RunContext) -> RunResult:
        """Run every step and report the result."""
        ...


class SkillLookup(Protocol):
    """Finds an enabled skill and its module's settings; ``SkillRegistry`` implements it."""

    def get(self, name: str) -> Skill:
        """An enabled skill by full name; raises ``KeyError`` if unknown or disabled."""
        ...

    def settings_for(self, skill_name: str) -> BaseModel:
        """The settings of the module providing the skill; raises ``KeyError`` like ``get``."""
        ...

    def network_for(self, skill_name: str) -> tuple[str, ...]:
        """The hosts the skill declares in its manifest; raises ``KeyError`` like ``get``."""
        ...


class RunLog(Protocol):
    """The audit log of one run (``Agent/Logs/<run_id>.md``); written by the runner only."""

    @property
    def path(self) -> str:
        """Vault-relative path of the log note."""
        ...

    def begin(self, plan: Plan, ctx: RunContext) -> None:
        """Record the start of the run."""
        ...

    def step(self, index: int, step: Step) -> None:
        """Record that step ``index`` (0-based) started."""
        ...

    def line(self, text: str) -> None:
        """Record a line: a skill log message, a step result or an error."""
        ...

    def command(self, record: CommandRecord) -> None:
        """Record an external command run through the command helper."""
        ...

    def finish(self, result: RunResult) -> None:
        """Record the outcome of the run."""
        ...


class EventSink(Protocol):
    """Keeps a record of events for monitoring (``JsonlEventLog``)."""

    def record(self, event: Event) -> None:
        """Store one event."""
        ...


class Notifier(Protocol):
    """Sends events and approval requests to the owner."""

    def notify(self, event: Event) -> None:
        """Report an event."""
        ...

    def ask_approval(self, task: Task, plan: Plan) -> None:
        """Tell the owner a plan is waiting for approval."""
        ...


class ModuleRef(BaseModel):
    """The object a module's ``claudechestra.modules`` entry point resolves to.

    ``claudechestra.toml`` ships inside ``package``; the loader reads it with
    ``importlib.resources``. ``settings_model`` validates the merged module settings.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    package: str
    settings_model: type[BaseModel] | None = None
