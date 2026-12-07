"""``status.json``: what the daemon is doing now, for monitoring.

``StatusTracker`` holds the current ``DaemonStatus`` and rewrites the file atomically on every
change: at startup, after each cycle, when a run starts, moves to the next step or finishes, every
poll interval (``Heartbeat``, so the heartbeat keeps moving during a long run) and on a clean stop.
Run progress comes through ``TrackingRunLog``, a ``RunLog`` wrapper, so neither the runner nor the
orchestrator knows about it. A failed write is logged and never stops a cycle or a run.
"""

import logging
import os
import tempfile
import threading
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from claudechestra.interfaces import RunContext, RunLog
from claudechestra.models import (
    CommandRecord,
    CurrentRun,
    DaemonStatus,
    ModuleStatus,
    Plan,
    RunResult,
    Step,
    SyncState,
)
from claudechestra.poller import CycleReport

log = logging.getLogger(__name__)


def write_status(path: Path, status: DaemonStatus) -> None:
    """Replace ``path`` atomically (temp file in the same dir, fsync, rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(status.model_dump_json(indent=2).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class StatusTracker:
    """Owns the daemon's ``DaemonStatus``; thread-safe, writes the file on every change."""

    def __init__(
        self,
        path: Path,
        clock: Callable[[], datetime],
        *,
        core_version: str,
        pid: int,
        modules: Sequence[ModuleStatus],
    ) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        now = clock()
        self._status = DaemonStatus(
            core_version=core_version,
            pid=pid,
            started_at=now,
            heartbeat_at=now,
            modules=list(modules),
        )
        self._update()

    @property
    def status(self) -> DaemonStatus:
        with self._lock:
            return self._status

    def beat(self) -> None:
        self._update(heartbeat_at=self._clock())

    def cycle_done(self, report: CycleReport) -> None:
        now = self._clock()
        sync = SyncState(ok=report.pull.ok, at=now, error=report.pull.error)
        self._update(heartbeat_at=now, last_poll_at=now, last_sync=sync, paused=report.paused)

    def run_started(self, plan: Plan, ctx: RunContext) -> None:
        run = CurrentRun(
            run_id=ctx.run_id,
            task_id=ctx.task_id,
            step=0,
            steps=len(plan.steps),
            started_at=self._clock(),
        )
        self._update(current_run=run)

    def step_started(self, index: int) -> None:
        with self._lock:
            run = self._status.current_run
        if run is not None:
            self._update(current_run=run.model_copy(update={"step": index + 1}))

    def run_finished(self) -> None:
        self._update(current_run=None)

    def stopped(self) -> None:
        self._update(stopped_at=self._clock(), current_run=None)

    def _update(self, **changes: Any) -> None:
        with self._lock:
            self._status = self._status.model_copy(update=changes)
            try:
                write_status(self._path, self._status)
            except OSError as e:
                log.error("could not write %s: %s", self._path, e)


class TrackingRunLog:
    """``RunLog`` that forwards everything to ``inner`` and reports run progress to the tracker.

    ``inner`` is always called first, so a status problem can never cost an audit-log line.
    """

    def __init__(self, inner: RunLog, tracker: StatusTracker) -> None:
        self._inner = inner
        self._tracker = tracker

    @property
    def path(self) -> str:
        return self._inner.path

    def begin(self, plan: Plan, ctx: RunContext) -> None:
        self._inner.begin(plan, ctx)
        self._tracker.run_started(plan, ctx)

    def step(self, index: int, step: Step) -> None:
        self._inner.step(index, step)
        self._tracker.step_started(index)

    def line(self, text: str) -> None:
        self._inner.line(text)

    def command(self, record: CommandRecord) -> None:
        self._inner.command(record)

    def finish(self, result: RunResult) -> None:
        self._inner.finish(result)
        self._tracker.run_finished()


class Heartbeat(threading.Thread):
    """Calls ``tracker.beat()`` every ``interval_s`` until ``stop`` is set."""

    def __init__(self, tracker: StatusTracker, interval_s: float, stop: threading.Event) -> None:
        super().__init__(name="claudechestra-heartbeat", daemon=True)
        self._tracker = tracker
        self._interval = interval_s
        self._stop_event = stop

    def run(self) -> None:
        while not self._stop_event.wait(self._interval):
            self._tracker.beat()
