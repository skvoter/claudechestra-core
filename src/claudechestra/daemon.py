"""The composition root and the daemon loop behind `claudechestra run`.

``build_daemon`` is the one place that creates the concrete adapters (vault sync, task store,
KB, run logs, runner, committer, planner, orchestrator, poller); everything else receives its
dependencies through constructors. Every event goes through ``RecordingNotifier``, so it is also
written to the event log in the state dir for monitoring, and ``status.json`` there tracks the
heartbeat, each cycle and the run in progress. ``Daemon.run_forever`` aborts a stale
rebase, then runs one poll cycle every ``poll_interval_s`` until the stop event is set. A task
left ``running`` by a crash is failed by the orchestrator on the first cycle.
"""

import logging
import os
import queue
import shutil
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from importlib.metadata import EntryPoint
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import FrameType
from typing import Protocol

from claudechestra import __version__
from claudechestra.config import CoreConfig, default_config_path
from claudechestra.events import EVENTS_DIR, JsonlEventLog, RecordingNotifier
from claudechestra.ids import new_run_id, random_suffix
from claudechestra.interfaces import Notifier, Planner, RunContext, RunLog, TaskNamer
from claudechestra.models import STATUS_FILE, Event, EventKind, ModuleStatus
from claudechestra.modules.loader import LoadReport, Which, discover, load_modules
from claudechestra.modules.registry import SkillRegistry
from claudechestra.modules.seed import LEDGER_FILE, KbSeeder, SeedLedger
from claudechestra.naming import make_claude_namer
from claudechestra.notify import LogNotifier
from claudechestra.orchestrator import Orchestrator
from claudechestra.planner.claude import make_claude_planner
from claudechestra.poller import AgentCommitter, CycleReport, Poller, RecordedPaths
from claudechestra.runner.audit import MarkdownRunLog
from claudechestra.runner.local import LocalRunner
from claudechestra.secrets import KeyringSecretStore, SecretStore
from claudechestra.status import Heartbeat, StatusTracker, TrackingRunLog
from claudechestra.vault.git import VaultSync
from claudechestra.vault.kb import MarkdownKnowledgeBase
from claudechestra.vault.store import MarkdownTaskStore

LOG_FILE = Path("Library/Logs/claudechestra/core.log")
"""Daemon log, relative to the home folder; outside the vault. [Guess]"""
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 5
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
MIN_HEARTBEAT_S = 1.0
"""Floor for the heartbeat interval (the config allows 30-60 s; tests use 0 for the loop)."""

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class RunDeps:
    """What `run` reads from the machine; tests pass their own through the CLI context."""

    config_path: Path
    home: Path
    secrets: SecretStore
    entry_points: Sequence[EntryPoint]
    env: Mapping[str, str]
    which: Which = shutil.which
    clock: Callable[[], datetime] = _now
    planner: Planner | None = None
    """``None`` builds the Claude planner from the Keychain key. [Guess] tests and e2e only."""
    namer: TaskNamer | None = None
    """``None`` builds the Claude task namer from the Keychain key (tests pass a fake)."""
    log_file: Path | None = None
    """``None`` means ``home / LOG_FILE``."""

    @classmethod
    def from_environment(cls, config_path: Path | None = None) -> "RunDeps":
        home = Path.home()
        return cls(
            config_path=config_path or default_config_path(home),
            home=home,
            secrets=KeyringSecretStore(),
            entry_points=discover(),
            env=os.environ,
        )

    def resolved_log_file(self) -> Path:
        return self.log_file or self.home / LOG_FILE


class Cycle(Protocol):
    """One poll cycle at a time; ``Poller`` implements it."""

    def run_cycle(self) -> CycleReport: ...


class Daemon:
    def __init__(
        self,
        *,
        sync: VaultSync,
        poller: Cycle,
        poll_interval_s: float,
        status: StatusTracker,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sync = sync
        self._poller = poller
        self._interval = poll_interval_s
        self._status = status
        self._timer = timer
        self._cycles = 0

    def startup(self) -> None:
        """Write the first status; abort a rebase a crash left in progress, so a pull can work."""
        self._status.beat()
        if self._sync.abort_stale_rebase():
            log.warning("aborted a stale rebase in the vault")

    def run_cycle(self) -> CycleReport:
        self._cycles += 1
        log.debug("cycle %d started", self._cycles)
        start = self._timer()
        report = self._poller.run_cycle()
        took = self._timer() - start
        self._status.cycle_done(report)
        log.info(
            "cycle %d done in %.1fs: pull=%s paused=%s handled=%d failed=%d archived=%d"
            " committed=%s push=%s",
            self._cycles,
            took,
            "ok" if report.pull.ok else "failed",
            report.paused,
            len(report.handled),
            len(report.failed),
            len(report.archived),
            report.committed,
            "-" if report.push is None else ("ok" if report.push.ok else "failed"),
        )
        return report

    def run_forever(self, stop: threading.Event) -> None:
        """Cycle until ``stop`` is set; a set during a cycle lets that cycle finish."""
        self.startup()
        heartbeat = Heartbeat(self._status, max(self._interval, MIN_HEARTBEAT_S), stop)
        heartbeat.start()
        log.info("daemon started, polling every %g s", self._interval)
        try:
            while not stop.is_set():
                try:
                    self.run_cycle()
                except Exception:
                    log.exception("poll cycle failed; trying again next cycle")
                if not stop.is_set():
                    log.debug("sleeping %g s", self._interval)
                stop.wait(self._interval)
        finally:
            stop.set()
            heartbeat.join()
            self._status.stopped()
        log.info("daemon stopped")


def build_daemon(config: CoreConfig, deps: RunDeps) -> Daemon:
    """Create every component from the config. Raises if the daemon cannot run safely."""
    clock = deps.clock
    notifier = RecordingNotifier(JsonlEventLog(config.state_dir / EVENTS_DIR), LogNotifier())
    report = load_modules(deps.entry_points, __version__, config, env=deps.env, which=deps.which)
    _report_modules(report, config, notifier, clock)
    registry = SkillRegistry(report)
    status = StatusTracker(
        config.state_dir / STATUS_FILE,
        clock,
        core_version=__version__,
        pid=os.getpid(),
        modules=[
            ModuleStatus(id=m.id, version=m.version, state=m.state, problems=list(m.problems))
            for m in report.modules
        ],
    )
    # The planner reads notes through its own KB instance, so its lookups never mix with
    # the runner's recorded writes; it gets only the read-only view.
    planner = deps.planner or make_claude_planner(
        deps.secrets,
        config.planner_model,
        config.output_root,
        kb=MarkdownKnowledgeBase(config.vault),
        skills=registry,
        read_roots=config.allowed_inputs,
    )

    vault = config.vault
    sync = VaultSync(vault)
    namer = deps.namer or make_claude_namer(deps.secrets, config.namer_model)
    store = MarkdownTaskStore(vault, clock, is_committed=sync.is_committed, namer=namer)
    run_logs, sync_notes = RecordedPaths(), RecordedPaths()
    runner = LocalRunner(
        skills=registry,
        read_roots=config.allowed_inputs,
        vault=vault,
        kb=MarkdownKnowledgeBase(vault),
        run_log_factory=_tracking(_recording(partial(MarkdownRunLog, vault), run_logs), status),
        timeout_s=config.run_timeout_s,
    )
    # Starter notes go through their own KB instance, so they never mix with run writes.
    seeder = KbSeeder(
        [m for m in report.modules if m.state == "enabled"],
        MarkdownKnowledgeBase(vault),
        SeedLedger(config.state_dir / LEDGER_FILE),
        notifier,
        clock,
    )
    committer = AgentCommitter(
        sync,
        agent=[store, run_logs, sync_notes],
        kb=[runner, seeder],
        notifier=notifier,
        clock=clock,
    )
    orchestrator = Orchestrator(
        store=store,
        planner=planner,
        runner=runner,
        notifier=notifier,
        skills_provider=registry.enabled_skills,
        clock=clock,
        new_run_id=lambda: new_run_id(clock(), random_suffix),
        checkpoint=committer.checkpoint,
        output_root=config.output_root,
    )
    poller = Poller(
        sync=sync,
        store=store,
        handler=orchestrator,
        committer=committer,
        sync_notes=sync_notes,
        notifier=notifier,
        vault=vault,
        clock=clock,
        seeder=seeder,
    )
    return Daemon(sync=sync, poller=poller, poll_interval_s=config.poll_interval_s, status=status)


def _recording(
    factory: Callable[[RunContext], RunLog], paths: RecordedPaths
) -> Callable[[RunContext], RunLog]:
    """Wrap a run log factory so each log's note is committed with the cycle."""

    def make(ctx: RunContext) -> RunLog:
        run_log = factory(ctx)
        paths.add(run_log.path)
        return run_log

    return make


def _tracking(
    factory: Callable[[RunContext], RunLog], status: StatusTracker
) -> Callable[[RunContext], RunLog]:
    """Wrap a run log factory so each run's progress shows in ``status.json``."""

    def make(ctx: RunContext) -> RunLog:
        return TrackingRunLog(factory(ctx), status)

    return make


def _report_modules(
    report: LoadReport, config: CoreConfig, notifier: Notifier, clock: Callable[[], datetime]
) -> None:
    """Log every module's state; notify ``MODULE_DISABLED`` for enabled ones that cannot run."""
    for m in report.modules:
        log.info("module %s %s: %s", m.id, m.version or "?", m.state)
        if m.state != "enabled" and m.id in config.enabled_modules:
            notifier.notify(
                Event(
                    ts=clock(),
                    kind=EventKind.MODULE_DISABLED,
                    message=f"module {m.id} {m.state}: {'; '.join(m.problems)}",
                )
            )
    for problem in report.problems:
        notifier.notify(Event(ts=clock(), kind=EventKind.MODULE_DISABLED, message=problem))


def configure_logging(
    log_file: Path, *, stderr: bool, level: str = "INFO"
) -> list[logging.Handler]:
    """Log the ``claudechestra`` loggers at ``level`` to a rotating file (and stderr).

    Returns the handlers.
    """
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            log_file, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    ]
    if stderr:
        handlers.append(logging.StreamHandler(sys.stderr))
    logger = logging.getLogger("claudechestra")
    logger.setLevel(level)
    formatter = logging.Formatter(LOG_FORMAT)
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return handlers


def install_stop_handlers(stop: threading.Event) -> Callable[[], None]:
    """SIGTERM and SIGINT set ``stop``; returns a function that restores the old handlers.

    The signal handler only queues the signal (``SimpleQueue.put`` is reentrant). Python runs it
    on the main thread between any two bytecodes, so the main thread may be inside a log call
    (logging again there re-enters the file handler) or holding ``stop``'s non-reentrant lock
    inside ``Event.wait`` (``stop.set()`` there would hang). A watcher thread logs the first
    signal, then sets ``stop``; later signals are ignored.
    """
    signals: queue.SimpleQueue[signal.Signals | None] = queue.SimpleQueue()

    def handler(signum: int, frame: FrameType | None) -> None:
        signals.put(signal.Signals(signum))

    def watch() -> None:
        received = signals.get()
        if received is not None:
            log.info("received %s, stopping after the current cycle", received.name)
            stop.set()

    watcher = threading.Thread(target=watch, name="claudechestra-stop", daemon=True)
    watcher.start()
    old = {s: signal.signal(s, handler) for s in (signal.SIGTERM, signal.SIGINT)}

    def restore() -> None:
        for s, previous in old.items():
            signal.signal(s, previous)
        signals.put(None)
        watcher.join()

    return restore
