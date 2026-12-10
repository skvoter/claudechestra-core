"""The poll cycle: pull, kill switch, handle tasks, archive, commit what the agent touched, push.

One cycle is ``Poller.run_cycle()``; the endless loop with sleep lives in the daemon (task 017).
Committing lives in ``AgentCommitter`` so the orchestrator can get its ``checkpoint`` (commit and
push before a run) without depending on the poller. Paths to commit come from ``TouchedPaths``
sources: the task store, run logs and sync notes under ``Agent/``, and the KB notes skills wrote
(``LocalRunner``), which are committed only through ``VaultSync.commit(kb_paths=...)``.
"""

import logging
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from claudechestra.interfaces import Notifier
from claudechestra.models import Event, EventKind, Task
from claudechestra.vault.git import GitError, SyncResult, SyncSafetyError, VaultSync
from claudechestra.vault.store import MarkdownTaskStore

STOP_FILE = "Agent/STOP.md"
"""Kill switch: while this file exists in the vault, cycles do nothing after the pull."""
LOGS = "Agent/Logs"
CHECKPOINT_MESSAGE = "agent: checkpoint before run"
HELD_MESSAGE = "uncommitted changes; waiting for the owner to commit"
MAX_LOGGED_PATHS = 10
"""A pull that changed more paths logs the first ones and ``and N more``. [Guess]"""

log = logging.getLogger(__name__)


class TouchedPaths(Protocol):
    """Something that records the vault-relative paths it changed, for committing."""

    def touched_paths(self) -> list[str]:
        """Paths changed since the last reset."""
        ...

    def reset_touched(self) -> None:
        """Forget the paths (after they were committed)."""
        ...


class RecordedPaths:
    """A plain ``TouchedPaths``: whoever writes a file calls ``add``. Run logs, sync notes."""

    def __init__(self) -> None:
        self._paths: dict[str, None] = {}

    def add(self, path: str) -> None:
        self._paths[path] = None

    def touched_paths(self) -> list[str]:
        return list(self._paths)

    def reset_touched(self) -> None:
        self._paths.clear()


class Seeder(Protocol):
    """Copies modules' starter notes into the KB once; ``KbSeeder`` implements it."""

    def seed(self) -> list[str]:
        """Write what is missing; one change line per module, for the commit message."""
        ...


class TaskHandler(Protocol):
    """Takes the next step for one task; ``Orchestrator`` implements it."""

    def handle(self, polled: Task) -> None: ...


class AgentCommitter:
    """Commits everything the agent touched as author ``agent`` and pushes."""

    def __init__(
        self,
        sync: VaultSync,
        *,
        agent: Sequence[TouchedPaths],
        kb: Sequence[TouchedPaths],
        notifier: Notifier,
        clock: Callable[[], datetime],
    ) -> None:
        self._sync = sync
        self._agent = tuple(agent)
        self._kb = tuple(kb)
        self._notifier = notifier
        self._clock = clock

    def commit(self, message: str) -> bool:
        """Commit all touched paths; True if a commit was made.

        Sources are reset only after a successful commit. Any failure, including a path the
        agent may not commit, is logged and notified as ``SYNC_ERROR`` and the paths are kept,
        so the next cycle tries again; nothing is ever silently dropped.
        """
        paths = _merged(self._agent)
        kb_paths = _merged(self._kb)
        if not paths and not kb_paths:
            log.debug("nothing to commit")
            return False
        try:
            committed = self._sync.commit(paths, message, kb_paths=kb_paths)
        except (GitError, SyncSafetyError, subprocess.TimeoutExpired) as e:
            log.error("agent commit failed; paths kept for the next cycle: %s", e)
            self._notifier.notify(
                Event(
                    ts=self._clock(),
                    kind=EventKind.SYNC_ERROR,
                    message=f"commit failed: {type(e).__name__}: {e}",
                )
            )
            return False
        for source in (*self._agent, *self._kb):
            source.reset_touched()
        if committed:
            log.info('committed "%s" (%d paths)', message, len(paths) + len(kb_paths))
        else:
            log.debug("nothing to commit")
        return committed

    def push(self) -> SyncResult:
        """Push; a failure is normal (the remote moved) and is retried after the next pull."""
        result = self._sync.push()
        if result.ok:
            log.debug("push ok")
        else:
            log.info("push failed, retried next cycle: %s", result.error)
        return result

    def checkpoint(self) -> None:
        """Commit and push now, e.g. so ``running`` is on the remote before a run starts."""
        self.commit(CHECKPOINT_MESSAGE)
        self.push()


@dataclass(frozen=True)
class CycleReport:
    pull: SyncResult
    paused: bool = False
    handled: tuple[str, ...] = ()
    """Task ids handled without an exception."""
    failed: tuple[tuple[str, str], ...] = ()
    """``(task id, error)`` for each task whose handling raised."""
    archived: tuple[str, ...] = ()
    committed: bool = False
    push: SyncResult | None = None
    """``None`` when paused: nothing is pushed then."""


class Poller:
    """Runs one poll cycle at a time over the vault."""

    def __init__(
        self,
        *,
        sync: VaultSync,
        store: MarkdownTaskStore,
        handler: TaskHandler,
        committer: AgentCommitter,
        sync_notes: RecordedPaths,
        notifier: Notifier,
        vault: Path,
        clock: Callable[[], datetime],
        timer: Callable[[], float] = time.monotonic,
        seeder: Seeder | None = None,
    ) -> None:
        self._sync = sync
        self._seeder = seeder
        """Run once, in the first cycle whose pull worked and that is not paused."""
        self._store = store
        self._handler = handler
        self._committer = committer
        self._sync_notes = sync_notes
        self._notifier = notifier
        self._vault = vault
        self._clock = clock
        self._timer = timer
        self._paused = False
        self._held: set[str] = set()
        """Task ids held last cycle, so each hold is reported once."""

    def run_cycle(self) -> CycleReport:
        before, start = self._sync.head(), self._timer()
        pull = self._sync.pull()
        if pull.ok:
            self._log_pull(before, self._timer() - start)
        else:
            self._pull_failed(pull)
            return CycleReport(pull=pull, push=self._committer.push())

        if (self._vault / STOP_FILE).exists():
            log.info("%s present: paused", STOP_FILE)
            self._set_paused(True)
            return CycleReport(pull=pull, paused=True)
        self._set_paused(False)

        handled: list[str] = []
        failed: list[tuple[str, str]] = []
        changes = self._seed()
        tasks = self._store.poll()
        held = self._store.held
        _log_poll(tasks, held)
        self._report_held(held)
        for task in tasks:
            log.debug("handling %s (%s)", task.id, task.status.value)
            start = self._timer()
            try:
                self._handler.handle(task)
                status = self._store.get(task.id).status
            except Exception as e:
                log.exception("handling %s failed", task.id)
                failed.append((task.id, f"{type(e).__name__}: {e}"))
                continue
            took = self._timer() - start
            log.debug("%s: %s -> %s (%.1fs)", task.id, task.status.value, status.value, took)
            handled.append(task.id)
            if status != task.status:
                changes.append(f"{status.value} {Path(task.id).stem}")

        archived = self._store.archive(self._clock())
        for task_id in archived:
            log.info("archived %s", task_id)
        committed = self._committer.commit("agent: " + ("; ".join(changes) or "sync"))
        return CycleReport(
            pull=pull,
            handled=tuple(handled),
            failed=tuple(failed),
            archived=tuple(archived),
            committed=committed,
            push=self._committer.push(),
        )

    def _seed(self) -> list[str]:
        """Seed starter notes once, after a good pull, so no new file can block that pull."""
        seeder, self._seeder = self._seeder, None
        if seeder is None:
            return []
        try:
            return seeder.seed()
        except Exception:
            log.exception("seeding starter notes failed")
            return []

    def _log_pull(self, before: str | None, took: float) -> None:
        """INFO with the changed paths when the pull moved ``HEAD``, else DEBUG; never raises."""
        try:
            after = self._sync.head()
            if before is None or after is None or after == before:
                log.debug("pull ok, nothing new (%.1fs)", took)
                return
            paths = self._sync.changed_paths(before, after)
        except (GitError, subprocess.TimeoutExpired) as e:
            log.warning("pull ok, but could not list what it changed: %s", e)
            return
        listed = ", ".join(paths[:MAX_LOGGED_PATHS])
        if len(paths) > MAX_LOGGED_PATHS:
            listed += f", and {len(paths) - MAX_LOGGED_PATHS} more"
        log.info("pulled %s..%s (%.1fs): %s", before[:7], after[:7], took, listed)

    def _pull_failed(self, pull: SyncResult) -> None:
        kind = "conflict" if pull.conflict else "error"
        detail = (pull.error or "").strip().splitlines()
        now = self._clock()
        rel = f"{LOGS}/sync-{now:%Y-%m-%d}.md"
        path = self._vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"- {now.isoformat(timespec='seconds')} pull failed ({kind}): ")
            f.write(f"{detail[0] if detail else 'no details'}\n")
        self._sync_notes.add(rel)
        log.warning("pull failed (%s): %s", kind, pull.error)
        self._notifier.notify(
            Event(
                ts=now,
                kind=EventKind.SYNC_CONFLICT if pull.conflict else EventKind.SYNC_ERROR,
                message=f"pull failed ({kind}); retrying next cycle: {pull.error}",
            )
        )

    def _report_held(self, held: list[str]) -> None:
        """Notify ``TASK_HELD`` when a task becomes held; forget tasks no longer held."""
        for task_id in held:
            if task_id not in self._held:
                self._notifier.notify(
                    Event(
                        ts=self._clock(),
                        kind=EventKind.TASK_HELD,
                        task_id=task_id,
                        message=HELD_MESSAGE,
                    )
                )
        self._held = set(held)

    def _set_paused(self, paused: bool) -> None:
        """Notify once when the kill switch turns on or off."""
        if paused == self._paused:
            return
        self._paused = paused
        kind = EventKind.PAUSED if paused else EventKind.RESUMED
        message = f"{STOP_FILE} present" if paused else f"{STOP_FILE} removed"
        self._notifier.notify(Event(ts=self._clock(), kind=kind, message=message))


def _log_poll(tasks: Sequence[Task], held: Sequence[str]) -> None:
    """INFO when the poll found tasks or held notes, DEBUG when it found nothing."""
    text = f"poll: {len(tasks)} tasks"
    if tasks:
        text += " (" + ", ".join(f"{Path(t.id).stem}={t.status.value}" for t in tasks) + ")"
    if held:
        text += f", {len(held)} held"
    log.log(logging.INFO if tasks or held else logging.DEBUG, text)


def _merged(sources: Sequence[TouchedPaths]) -> list[str]:
    return list(dict.fromkeys(p for source in sources for p in source.touched_paths()))
