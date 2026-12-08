"""Task notes as markdown files in the vault's ``Agent/`` folder (the Phase 1 task store).

File I/O only: parsing and editing note text live in ``claudechestra.vault.note``. The store
records every vault-relative path it changes so the poller can commit exactly those. It stays
git-unaware: an injected ``is_committed`` predicate (``VaultSync.is_committed``) decides which
notes may be acted on. An uncommitted inbox note waits in the Inbox; a task note with uncommitted
changes the agent did not make itself is *held* (not returned, not archived) until the owner
commits it, so the agent never commits the owner's edits under its own name.

An inbox note without frontmatter is a plain request: on pickup it is written to ``Agent/Tasks/``
with ``status: new`` and ``created`` (the pickup time) added in front of the owner's text.

``MarkdownTaskReader`` is the read-only view for monitoring: it lists and reads notes in all three
folders and has no way to change them.
"""

import logging
import os
import re
import tempfile
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import get_args

from claudechestra.ids import next_task_number, slugify, task_note_name
from claudechestra.interfaces import TaskNamer
from claudechestra.models import Task, TaskEntry, TaskFolder, TaskStatus
from claudechestra.vault import note

INBOX = "Agent/Inbox"
TASKS = "Agent/Tasks"
ARCHIVE = "Agent/Archive"
FOLDERS: dict[TaskFolder, str] = {"inbox": INBOX, "tasks": TASKS, "archive": ARCHIVE}
DATED_FOLDERS = (TASKS, ARCHIVE)
"""Folders whose notes live in ``<YYYY-MM-DD>/`` day folders (older notes may sit at the top)."""
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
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
        namer: TaskNamer,
    ) -> None:
        self._vault = vault
        self._clock = clock
        self._is_committed = is_committed
        self._namer = namer
        self._touched: dict[str, None] = {}
        self._skipped: list[SkippedNote] = []
        self._held: list[str] = []

    # --- TaskSource ------------------------------------------------------------------------

    def poll(self) -> list[Task]:
        """Pick up new, committed inbox notes, then return tasks that need agent action.

        A task needing action is returned only if its note is committed or the agent changed it
        itself; otherwise it is held (``held``) until the owner commits it.
        """
        self._skipped = []
        self._held = []
        for rel in _list_notes(self._vault, INBOX):
            self._pick_up(rel)
        tasks = []
        for rel in _list_notes(self._vault, TASKS, days=True):
            task = self._parse(rel)
            if task is None or task.status not in _ACTIONABLE:
                continue
            if self._settled(rel):
                tasks.append(task)
            else:
                log.info("task note %s has uncommitted owner changes; held", rel)
                self._held.append(rel)
        return tasks

    @property
    def held(self) -> list[str]:
        """Task ids the last ``poll`` held back because of uncommitted owner changes."""
        return list(self._held)

    @property
    def skipped(self) -> list[SkippedNote]:
        """Notes that could not be parsed by the last ``poll`` or ``archive``."""
        return list(self._skipped)

    # --- TaskStore -------------------------------------------------------------------------

    def get(self, task_id: str) -> Task:
        """Read a task note; ``task_id`` is ``Agent/Tasks/<name>.md``."""
        return note.parse_note(task_id, _read(self._task_path(task_id)))

    def update(
        self,
        task_id: str,
        *,
        status: TaskStatus | None = None,
        run_id: str | None = None,
        plan_sha: str | None = None,
    ) -> None:
        """Set the given frontmatter fields; ``None`` leaves a field unchanged."""
        text = _read(self._task_path(task_id))
        self._write(task_id, note.set_fields(text, status=status, run_id=run_id, plan_sha=plan_sha))

    def append_section(self, task_id: str, section: str, text: str) -> None:
        """Replace the body of ``## Plan`` or ``## Result`` (adding the section if missing)."""
        name = _section(section)
        old = _read(self._task_path(task_id))
        self._write(task_id, note.replace_section(old, name, text))

    def read_section(self, task_id: str, section: str) -> str | None:
        """Return the text under ``## Plan`` or ``## Result`` as written, or ``None``."""
        name = _section(section)
        return note.read_section(_read(self._task_path(task_id)), name)

    # --- housekeeping ----------------------------------------------------------------------

    def archive(self, now: datetime | None = None) -> list[str]:
        """Move done/failed/rejected notes untouched for 7 days to ``Agent/Archive/<day>/``.

        A note keeps its day folder; an older note directly in ``Agent/Tasks/`` goes to the day
        of its file mtime. A day folder left empty is removed.
        """
        cutoff = ((now or self._clock()) - ARCHIVE_AFTER).timestamp()
        self._skipped = []
        moved = []
        for rel in _list_notes(self._vault, TASKS, days=True):
            task = self._parse(rel)
            if task is None or task.status not in _FINISHED or not self._settled(rel):
                continue
            mtime = (self._vault / rel).stat().st_mtime
            if mtime >= cutoff:
                continue
            parent = PurePosixPath(rel).parent
            dated = str(parent) != TASKS
            day = parent.name if dated else f"{datetime.fromtimestamp(mtime):%Y-%m-%d}"
            target = self._free_target(f"{ARCHIVE}/{day}", PurePosixPath(rel).name)
            moved.append(self._move(rel, target))
            if dated and not any((self._vault / parent).iterdir()):
                (self._vault / parent).rmdir()
        return moved

    def touched_paths(self) -> list[str]:
        """Vault-relative paths changed since the last reset; a move lists both sides."""
        return list(self._touched)

    def reset_touched(self) -> None:
        """Forget touched paths (after they were committed)."""
        self._touched.clear()

    # --- internals -------------------------------------------------------------------------

    def _pick_up(self, rel: str) -> None:
        """Move a committed inbox request to ``Agent/Tasks/<day>/<number>-<created>-<slug>.md``.

        A plain note (no frontmatter) gains ``status: new`` and ``created`` on the way.
        """
        text = _read_or_skip(self._vault, rel, self._skipped)
        if text is None:
            return
        plain = not note.has_frontmatter(text)
        if plain and not text.strip():
            return
        task = None if plain else _parse_text_or_skip(rel, text, self._skipped)
        if not plain and (task is None or task.status is not TaskStatus.NEW):
            return
        if not self._is_committed(rel):
            log.debug("inbox note %s waits until the owner commits it", rel)
            return
        now = self._clock()
        if plain:
            text = note.add_frontmatter(text, created=now)
            task = note.parse_note(rel, text)
        assert task is not None
        target = self._new_task_path(rel, task, now)
        if plain:
            _atomic_write(self._vault / target, text)
            (self._vault / rel).unlink()
            self._touch(rel)
            self._touch(target)
        else:
            self._move(rel, target)
        log.info("picked up %s as %s%s", rel, target, " (no frontmatter; added)" if plain else "")

    def _new_task_path(self, rel: str, task: Task, now: datetime) -> str:
        """``Agent/Tasks/<pickup day>/<next number>-<created>-<slug>.md`` (clash-safe)."""
        names = [
            PurePosixPath(n).name
            for folder in (TASKS, ARCHIVE)
            for n in _list_notes(self._vault, folder, days=True)
        ]
        name = task_note_name(next_task_number(names), task.created, self._slug(rel, task))
        return self._free_target(f"{TASKS}/{now.astimezone():%Y-%m-%d}", name)

    def _slug(self, rel: str, task: Task) -> str:
        """Claude's slug, cleaned; else from the note's heading, its text, or ``task``."""
        try:
            slug = slugify(self._namer.suggest_slug(task.title, task.body))
        except Exception as e:  # any namer failure must not block pickup
            log.warning("no slug from the namer for %s (%s); using the note's text", rel, e)
        else:
            if slug:
                return slug
            log.warning("namer gave no usable slug for %s; using the note's text", rel)
        has_heading = task.title != PurePosixPath(rel).stem
        return (slugify(task.title) if has_heading else "") or slugify(task.body) or "task"

    def _settled(self, rel: str) -> bool:
        """Committed, or changed only by the agent itself (e.g. after a failed commit)."""
        return rel in self._touched or self._is_committed(rel)

    def _task_path(self, task_id: str) -> Path:
        return checked_note_path(self._vault, task_id, (TASKS,))

    def _parse(self, rel: str) -> Task | None:
        return _parse_or_skip(self._vault, rel, self._skipped)

    def _write(self, task_id: str, text: str) -> None:
        """Atomically replace the note (temp file + rename); no-op if the text is unchanged."""
        path = self._vault / task_id
        if path.is_file() and _read(path) == text:
            return
        _atomic_write(path, text)
        self._touch(task_id)

    def _move(self, rel: str, target: str) -> str:
        """Rename note ``rel`` to the free path ``target``; return ``target``."""
        os.rename(self._vault / rel, self._vault / target)
        self._touch(rel)
        self._touch(target)
        return target

    def _free_target(self, folder: str, name: str) -> str:
        """``<folder>/<name>``, or ``<stem>-2.md``, ... if that is taken; creates ``folder``."""
        (self._vault / folder).mkdir(parents=True, exist_ok=True)
        path = PurePosixPath(name)
        target = f"{folder}/{name}"
        n = 2
        while (self._vault / target).exists():
            target = f"{folder}/{path.stem}-{n}{path.suffix}"
            n += 1
        return target

    def _touch(self, rel: str) -> None:
        self._touched[rel] = None


class MarkdownTaskReader:
    """Read-only view of the task notes in ``Agent/Inbox``, ``Agent/Tasks`` and ``Agent/Archive``.

    For monitoring: it has no write methods, never runs git and records no touched paths.
    """

    def __init__(self, vault: Path) -> None:
        self._vault = vault
        self._skipped: list[SkippedNote] = []

    def list_tasks(
        self,
        statuses: Collection[TaskStatus] | None = None,
        *,
        folders: Collection[TaskFolder] = ("inbox", "tasks", "archive"),
    ) -> list[TaskEntry]:
        """Parseable notes in ``folders`` with a status in ``statuses`` (all if ``None``).

        Newest change first; ties by id. Unreadable notes go to ``skipped``.
        """
        self._skipped = []
        entries = []
        for folder in folders:
            path = FOLDERS[folder]
            for rel in _list_notes(self._vault, path, days=path in DATED_FOLDERS):
                task = _parse_or_skip(self._vault, rel, self._skipped)
                if task is not None and (statuses is None or task.status in statuses):
                    entries.append(self._entry(task, folder))
        entries.sort(key=lambda e: e.task.id)
        entries.sort(key=lambda e: e.updated, reverse=True)
        return entries

    def read(self, task_id: str) -> TaskEntry:
        """One note from any of the three folders.

        Raises ``TaskIdError`` for an id outside them, ``FileNotFoundError`` if missing and
        ``NoteFormatError`` if it cannot be parsed.
        """
        path = checked_note_path(self._vault, task_id, tuple(FOLDERS.values()))
        task = note.parse_note(task_id, _read(path))
        folder = next(f for f, rel in FOLDERS.items() if task_id.startswith(rel + "/"))
        return self._entry(task, folder)

    def read_section(self, task_id: str, section: str) -> str | None:
        """The text under ``## Plan`` or ``## Result`` as written, or ``None``."""
        name = _section(section)
        path = checked_note_path(self._vault, task_id, tuple(FOLDERS.values()))
        return note.read_section(_read(path), name)

    @property
    def skipped(self) -> list[SkippedNote]:
        """Notes the last ``list_tasks`` could not parse."""
        return list(self._skipped)

    def _entry(self, task: Task, folder: TaskFolder) -> TaskEntry:
        mtime = (self._vault / task.id).stat().st_mtime
        return TaskEntry(
            task=task, folder=folder, updated=datetime.fromtimestamp(mtime).astimezone()
        )


def checked_note_path(vault: Path, task_id: str, folders: Sequence[str]) -> Path:
    """The path of note ``task_id``: ``<folder>/<name>.md`` for one of ``folders``, or
    ``<folder>/<YYYY-MM-DD>/<name>.md`` for one of them that has day folders (Tasks, Archive).

    Refuses ``..``, hidden names, other subfolders and symlinks that resolve outside that folder,
    so an untrusted id (e.g. from a monitoring URL) can never reach another file.
    """
    parent, _, name = task_id.rpartition("/")
    folder, _, day = parent.rpartition("/")
    if not (folder in folders and folder in DATED_FOLDERS and _DAY.fullmatch(day)):
        folder, day = parent, ""
    if (
        folder not in folders
        or not name.endswith(".md")
        or name.startswith(".")
        or "\\" in name
        or name in (".", "..")
    ):
        forms = [f"{f}/<name>.md" for f in folders]
        forms += [f"{f}/<YYYY-MM-DD>/<name>.md" for f in folders if f in DATED_FOLDERS]
        raise TaskIdError(f"task id must be {' or '.join(forms)}: {task_id!r}")
    path = vault / task_id
    if path.resolve().parent != vault.resolve() / folder / day:
        raise TaskIdError(f"task id resolves outside {parent}: {task_id!r}")
    return path


def _list_notes(vault: Path, folder: str, *, days: bool = False) -> Iterator[str]:
    """Vault-relative paths of ``*.md`` files directly in ``folder``, sorted; with ``days``,
    then those in its ``YYYY-MM-DD`` subfolders (symlinked ones skipped), sorted by day."""
    path = vault / folder
    if not path.is_dir():
        return
    children = sorted(path.iterdir())
    for child in children:
        if child.suffix == ".md" and not child.name.startswith(".") and child.is_file():
            yield f"{folder}/{child.name}"
    if days:
        for child in children:
            if _DAY.fullmatch(child.name) and child.is_dir() and not child.is_symlink():
                yield from _list_notes(vault, f"{folder}/{child.name}")


def _parse_or_skip(vault: Path, rel: str, skipped: list[SkippedNote]) -> Task | None:
    text = _read_or_skip(vault, rel, skipped)
    return None if text is None else _parse_text_or_skip(rel, text, skipped)


def _read_or_skip(vault: Path, rel: str, skipped: list[SkippedNote]) -> str | None:
    try:
        return _read(vault / rel)
    except UnicodeDecodeError as e:
        _skip(rel, e, skipped)
        return None


def _parse_text_or_skip(rel: str, text: str, skipped: list[SkippedNote]) -> Task | None:
    try:
        return note.parse_note(rel, text)
    except note.NoteFormatError as e:
        _skip(rel, e, skipped)
        return None


def _skip(rel: str, error: Exception, skipped: list[SkippedNote]) -> None:
    log.warning("skipping unreadable note %s: %s", rel, error)
    skipped.append(SkippedNote(rel, str(error)))


def _atomic_write(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` via a temp file in the same folder and a rename."""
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


def _read(path: Path) -> str:
    with path.open(encoding="utf-8", newline="") as f:
        return f.read()


def _section(section: str) -> note.SectionName:
    for name in _SECTIONS:
        if section == name:
            return name
    raise ValueError(f"section must be one of {_SECTIONS}: {section!r}")
