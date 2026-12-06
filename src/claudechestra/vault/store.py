"""Task notes as markdown files in the vault's ``Agent/`` folder (the Phase 1 task store).

File I/O only: parsing and editing note text live in ``claudechestra.vault.note``. The store
records every vault-relative path it changes so the poller can commit exactly those. It stays
git-unaware: an injected ``is_committed`` predicate (``VaultSync.is_committed``) decides which
inbox notes are committed and may be picked up; an uncommitted one waits in the Inbox.
"""

import logging
import os
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import get_args

from claudechestra.models import Task, TaskStatus
from claudechestra.vault import note

INBOX = "Agent/Inbox"
TASKS = "Agent/Tasks"
ARCHIVE = "Agent/Archive"
ARCHIVE_AFTER = timedelta(days=7)
"""Finished tasks move to the archive once their file is older than this (by mtime)."""

_ACTIONABLE = {TaskStatus.NEW, TaskStatus.APPROVED, TaskStatus.REJECTED, TaskStatus.RUNNING}
_FINISHED = {TaskStatus.DONE, TaskStatus.FAILED, TaskStatus.REJECTED}
_SECTIONS: tuple[note.SectionName, ...] = get_args(note.SectionName)

log = logging.getLogger(__name__)


class TaskIdError(ValueError):
    """The task id is not a note directly inside ``Agent/Tasks/``."""


@dataclass(frozen=True)
class SkippedNote:
    """A note that could not be read; it is left where it is."""

    path: str
    """Vault-relative path."""
    reason: str


class MarkdownTaskStore:
    """``TaskSource`` and ``TaskStore`` over the ``Agent/`` Inbox, Tasks and Archive folders."""

    def __init__(
        self,
        vault: Path,
        clock: Callable[[], datetime],
        *,
        is_committed: Callable[[str], bool],
    ) -> None:
        self._vault = vault
        self._clock = clock
        self._is_committed = is_committed
        self._touched: dict[str, None] = {}
        self._skipped: list[SkippedNote] = []

    # --- TaskSource ------------------------------------------------------------------------

    def poll(self) -> list[Task]:
        """Pick up new, committed inbox notes, then return tasks that need agent action."""
        self._skipped = []
        for rel in self._notes(INBOX):
            task = self._parse(rel)
            if task is None or task.status is not TaskStatus.NEW:
                continue
            if self._is_committed(rel):
                self._move(rel, TASKS)
            else:
                log.debug("inbox note %s waits until the owner commits it", rel)
        tasks = (self._parse(rel) for rel in self._notes(TASKS))
        return [t for t in tasks if t is not None and t.status in _ACTIONABLE]

    @property
    def skipped(self) -> list[SkippedNote]:
        """Notes that could not be parsed by the last ``poll`` or ``archive``."""
        return list(self._skipped)

    # --- TaskStore -------------------------------------------------------------------------

    def get(self, task_id: str) -> Task:
        """Read a task note; ``task_id`` is ``Agent/Tasks/<name>.md``."""
        return note.parse_note(task_id, self._read(self._task_path(task_id)))

    def update(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        run_id: str | None = None,
        plan_sha: str | None = None,
    ) -> None:
        """Set the given frontmatter fields; ``None`` leaves a field unchanged."""
        text = self._read(self._task_path(task_id))
        self._write(task_id, note.set_fields(text, status=status, run_id=run_id, plan_sha=plan_sha))

    def append_section(self, task_id: str, section: str, text: str) -> None:
        """Replace the body of ``## Plan`` or ``## Result`` (adding the section if missing)."""
        name = _section(section)
        old = self._read(self._task_path(task_id))
        self._write(task_id, note.replace_section(old, name, text))

    def read_section(self, task_id: str, section: str) -> str | None:
        """Return the text under ``## Plan`` or ``## Result`` as written, or ``None``."""
        name = _section(section)
        return note.read_section(self._read(self._task_path(task_id)), name)

    # --- housekeeping ----------------------------------------------------------------------

    def archive(self, now: datetime | None = None) -> list[str]:
        """Move done/failed/rejected notes untouched for 7 days to ``Agent/Archive/``."""
        cutoff = ((now or self._clock()) - ARCHIVE_AFTER).timestamp()
        self._skipped = []
        moved = []
        for rel in self._notes(TASKS):
            task = self._parse(rel)
            if task is None or task.status not in _FINISHED:
                continue
            if (self._vault / rel).stat().st_mtime < cutoff:
                moved.append(self._move(rel, ARCHIVE))
        return moved

    def touched_paths(self) -> list[str]:
        """Vault-relative paths changed since the last reset; a move lists both sides."""
        return list(self._touched)

    def reset_touched(self) -> None:
        """Forget touched paths (after they were committed)."""
        self._touched.clear()

    # --- internals -------------------------------------------------------------------------

    def _task_path(self, task_id: str) -> Path:
        folder, _, name = task_id.rpartition("/")
        if (
            folder != TASKS
            or not name.endswith(".md")
            or name.startswith(".")
            or "\\" in name
            or name in (".", "..")
        ):
            raise TaskIdError(f"task id must be {TASKS}/<name>.md: {task_id!r}")
        path = self._vault / task_id
        if path.resolve().parent != self._vault.resolve() / TASKS:
            raise TaskIdError(f"task id resolves outside {TASKS}: {task_id!r}")
        return path

    def _notes(self, folder: str) -> Iterator[str]:
        """Vault-relative paths of ``*.md`` files directly in ``folder``, sorted."""
        path = self._vault / folder
        if not path.is_dir():
            return
        for child in sorted(path.iterdir()):
            if child.suffix == ".md" and not child.name.startswith(".") and child.is_file():
                yield f"{folder}/{child.name}"

    def _parse(self, rel: str) -> Task | None:
        try:
            return note.parse_note(rel, self._read(self._vault / rel))
        except (note.NoteFormatError, UnicodeDecodeError) as e:
            log.warning("skipping unreadable note %s: %s", rel, e)
            self._skipped.append(SkippedNote(rel, str(e)))
            return None

    @staticmethod
    def _read(path: Path) -> str:
        with path.open(encoding="utf-8", newline="") as f:
            return f.read()

    def _write(self, task_id: str, text: str) -> None:
        """Atomically replace the note (temp file + rename); no-op if the text is unchanged."""
        path = self._vault / task_id
        if path.is_file() and self._read(path) == text:
            return
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(text.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        self._touch(task_id)

    def _move(self, rel: str, folder: str) -> str:
        """Move a note into ``folder`` without overwriting; return its new vault-relative path."""
        (self._vault / folder).mkdir(parents=True, exist_ok=True)
        name = Path(rel)
        target = f"{folder}/{name.name}"
        n = 2
        while (self._vault / target).exists():
            target = f"{folder}/{name.stem}-{n}{name.suffix}"
            n += 1
        os.rename(self._vault / rel, self._vault / target)
        self._touch(rel)
        self._touch(target)
        return target

    def _touch(self, rel: str) -> None:
        self._touched[rel] = None


def _section(section: str) -> note.SectionName:
    for name in _SECTIONS:
        if section == name:
            return name
    raise ValueError(f"section must be one of {_SECTIONS}: {section!r}")
