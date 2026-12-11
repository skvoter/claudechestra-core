"""Domain models shared by core, modules and monitoring. Validation only, no I/O."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

Risk = Literal["read", "write", "destructive"]
"""Risk level of a step: ``write`` creates new files only; ``destructive`` overwrites or deletes."""


class _Model(BaseModel):
    """Base for all core models: immutable and strict about unknown fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class TaskStatus(StrEnum):
    """Status of a task note, as written in its frontmatter."""

    NEW = "new"
    PLANNED = "planned"
    APPROVED = "approved"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    REJECTED = "rejected"


class Task(_Model):
    """A task note: the owner's request plus the agent-managed frontmatter."""

    id: str
    """Note path relative to the vault."""
    title: str
    body: str
    """The request text."""
    status: TaskStatus
    created: datetime
    skill_hint: str | None = None
    inputs: list[str] = []
    run_id: str | None = None
    plan_sha: str | None = None
    owner_comment: str | None = None
    """Owner feedback found under ``## Plan`` when re-planning."""


TaskFolder = Literal["inbox", "tasks", "archive"]
"""Where a task note lives: ``Agent/Inbox``, ``Agent/Tasks`` or ``Agent/Archive``."""


class TaskEntry(_Model):
    """A task note as listed by the read-only reader: the task, its folder, its last change."""

    task: Task
    folder: TaskFolder
    updated: datetime
    """The note file's modification time."""


class StepPreview(_Model):
    """What a skill expects to produce and run for given inputs, shown in the plan."""

    outputs: list[str]
    commands: list[str]


class Step(_Model):
    """One planned skill invocation."""

    skill: str
    inputs: dict[str, Any]
    """Validated against the skill's input schema elsewhere."""
    outputs: list[str]
    commands: list[str]
    risk: Risk
    network: list[str] = []
    """Hosts the skill declares (task 044); approved with the plan, compared by the runner."""


class Plan(_Model):
    """The steps proposed for a task; rendering and hashing live in ``plan_render``."""

    steps: list[Step]
    summary: str
    run_id: str


class RunResult(_Model):
    """Outcome of running an approved plan."""

    status: Literal["done", "failed"]
    outputs: list[str]
    errors: list[str]
    log_path: str
    """Vault-relative path of the run log note."""


class SkillResult(_Model):
    """Outcome of one skill run."""

    outputs: list[str]
    message: str


class CommandResult(_Model):
    """Outcome of an external command run through the runner's command helper."""

    exit_code: int
    output_tail: str
    timed_out: bool


class CommandRecord(_Model):
    """One external command as the audit log records it (``specs/safety.md`` Audit)."""

    tool: str
    argv: list[str]
    """Arguments as passed, paths as strings; the tool name is not included."""
    exit_code: int
    duration_s: float
    timed_out: bool
    output_tail: str


class NoteRef(_Model):
    """A knowledge-base note found by a search."""

    path: str
    title: str
    tags: tuple[str, ...] = ()


class EventKind(StrEnum):
    """Kinds of events written to ``events.jsonl`` for monitoring."""

    TASK_PICKED_UP = "task_picked_up"
    TASK_PLANNED = "task_planned"
    TASK_APPROVED = "task_approved"
    RUN_STARTED = "run_started"
    RUN_DONE = "run_done"
    RUN_FAILED = "run_failed"
    PLAN_HASH_MISMATCH = "plan_hash_mismatch"
    INVALID_TRANSITION = "invalid_transition"
    PLANNER_ERROR = "planner_error"
    SYNC_CONFLICT = "sync_conflict"
    SYNC_ERROR = "sync_error"
    MODULE_DISABLED = "module_disabled"
    MODULE_SEEDED = "module_seeded"
    PAUSED = "paused"
    RESUMED = "resumed"
    TASK_HELD = "task_held"
    """A task note has uncommitted owner changes; the agent waits until they are committed."""


class Event(_Model):
    """A task, run, sync or module event."""

    ts: datetime
    kind: EventKind
    task_id: str | None = None
    run_id: str | None = None
    message: str


STATUS_FILE = "status.json"
"""The daemon's heartbeat file in the state dir, read by monitoring."""


class SyncState(_Model):
    """Result of the last pull."""

    ok: bool
    at: datetime
    error: str | None = None


class CurrentRun(_Model):
    """The run in progress."""

    run_id: str
    task_id: str
    step: int
    """1-based step now running; 0 before the first step starts."""
    steps: int
    started_at: datetime


class ModuleStatus(_Model):
    """A loaded module's state, as the loader reported it."""

    id: str
    version: str | None
    state: str
    """Loader state: ``enabled``, ``disabled`` or ``invalid``."""
    problems: list[str] = []
    unavailable: dict[str, str] = {}
    """Skill name -> why it is unavailable (a missing system tool of its own)."""
    network: dict[str, list[str]] = {}
    """Skill name -> the hosts it declares."""


class DaemonStatus(_Model):
    """``status.json``: what the daemon is doing now. Runtime facts only, never config values."""

    schema_version: int = 1
    core_version: str
    pid: int
    started_at: datetime
    heartbeat_at: datetime
    """Moved every poll interval by a thread, even during a long run: the process is alive."""
    last_poll_at: datetime | None = None
    """Set after each cycle: the loop is making progress."""
    last_sync: SyncState | None = None
    paused: bool = False
    current_run: CurrentRun | None = None
    modules: list[ModuleStatus] = []
    stopped_at: datetime | None = None
    """Set on a clean stop; missing after a crash."""
