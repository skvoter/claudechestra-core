"""The composition root and the daemon loop, on real git repos with the fake module."""

import logging
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from pathlib import Path

import pytest

from claudechestra.daemon import (
    Daemon,
    build_daemon,
    configure_logging,
    install_stop_handlers,
)
from claudechestra.events import EVENTS_DIR, event_files
from claudechestra.models import (
    STATUS_FILE,
    DaemonStatus,
    Event,
    EventKind,
    Plan,
    Step,
    Task,
    TaskStatus,
)
from claudechestra.orchestrator import INTERRUPTED_MESSAGE
from claudechestra.planner.claude import PlanningError
from claudechestra.poller import CycleReport
from claudechestra.status import StatusTracker
from claudechestra.vault.git import SyncResult, VaultSync
from claudechestra.vault.note import set_fields
from tests.fakes import FakeNamer, FakePlanner, FakeSecretStore
from tests.gitrepo import Vaults, git, needs_git, owner_commit, phone_push, phone_read
from tests.rundeps import FAKE, NOTE, OPS, make_config, make_deps, picked, which_from

# --- build_daemon: every component wired -------------------------------------------------


@needs_git
def test_running_task_left_by_a_crash_fails_on_first_cycle(tmp_path: Path, vaults: Vaults) -> None:
    note = NOTE.replace("status: new", "status: running").replace(
        "run_id:", "run_id: 20261205-2110-dead"
    )
    phone_push(vaults, "Agent/Tasks/crashed.md", note)
    daemon = build_daemon(make_config(tmp_path, vaults.mac), make_deps(tmp_path))

    daemon.run_cycle()

    text = phone_read(vaults, "Agent/Tasks/crashed.md")
    assert "status: failed" in text
    assert INTERRUPTED_MESSAGE in text


def test_missing_api_key_fails_at_build(tmp_path: Path) -> None:
    deps = make_deps(tmp_path, planner=None, secrets=FakeSecretStore())

    with pytest.raises(PlanningError, match="Keychain"):
        build_daemon(make_config(tmp_path, tmp_path / "vault"), deps)


def test_real_planner_is_built_from_the_keychain_key(tmp_path: Path) -> None:
    deps = make_deps(tmp_path, planner=None)

    assert isinstance(build_daemon(make_config(tmp_path, tmp_path / "vault"), deps), Daemon)


def test_read_root_inside_the_vault_fails_at_build(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    config = make_config(tmp_path, vault, allowed_inputs=[vault / "KB"])

    with pytest.raises(ValueError, match="overlaps the vault"):
        build_daemon(config, make_deps(tmp_path))


def test_enabled_module_that_cannot_load_is_reported(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = make_config(tmp_path, tmp_path / "vault", enabled_modules=["fake", "ghost"])
    deps = make_deps(tmp_path, which=which_from({}))

    with caplog.at_level(logging.INFO, logger="claudechestra"):
        build_daemon(config, deps)

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("module_disabled" in m and "fake" in m and "fake-tool" in m for m in warnings)
    assert any("module_disabled" in m and "ghost" in m for m in warnings)


def recorded(tmp_path: Path) -> list[Event]:
    """Events the daemon wrote to the event log in the test config's state dir."""
    return [
        Event.model_validate_json(line)
        for path in event_files(tmp_path / "state" / EVENTS_DIR)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


@needs_git
def test_cycle_events_are_recorded(tmp_path: Path, vaults: Vaults) -> None:
    phone_push(vaults, "Agent/Inbox/echo.md", NOTE)
    daemon = build_daemon(make_config(tmp_path, vaults.mac), make_deps(tmp_path))

    daemon.run_cycle()

    events = [(e.kind, e.task_id) for e in recorded(tmp_path)]
    assert (EventKind.TASK_PICKED_UP, picked()) in events
    assert (EventKind.TASK_PLANNED, picked()) in events
    assert not (Path.cwd() / "~").exists()


@needs_git
def test_injected_namer_names_picked_up_tasks(tmp_path: Path, vaults: Vaults) -> None:
    phone_push(vaults, "Agent/Inbox/echo.md", NOTE)
    deps = make_deps(
        tmp_path, namer=FakeNamer("echo-hello"), clock=lambda: datetime(2026, 12, 20, 12, 0)
    )

    build_daemon(make_config(tmp_path, vaults.mac), deps).run_cycle()

    task = "Agent/Tasks/2026-12-20/0001-20261205-2110-echo-hello.md"
    assert (vaults.mac / task).exists()
    assert "status: planned" in (vaults.mac / task).read_text()


def test_daemon_builds_without_key_when_planner_is_given(tmp_path: Path) -> None:
    deps = make_deps(tmp_path, namer=None, secrets=FakeSecretStore())

    assert isinstance(build_daemon(make_config(tmp_path, tmp_path / "vault"), deps), Daemon)


def test_module_disabled_is_recorded(tmp_path: Path) -> None:
    config = make_config(tmp_path, tmp_path / "vault", enabled_modules=["fake", "ghost"])

    build_daemon(config, make_deps(tmp_path))

    disabled = [e for e in recorded(tmp_path) if e.kind is EventKind.MODULE_DISABLED]
    assert any("ghost" in e.message for e in disabled)


@needs_git
def test_status_written_at_startup(tmp_path: Path, vaults: Vaults) -> None:
    daemon = build_daemon(make_config(tmp_path, vaults.mac), make_deps(tmp_path))

    daemon.startup()

    status = read_status(tmp_path)
    assert status.pid == os.getpid()
    assert status.last_poll_at is None
    assert [m.id for m in status.modules] == ["fake"]


@needs_git
def test_cycle_updates_last_poll_and_sync(tmp_path: Path, vaults: Vaults) -> None:
    daemon = build_daemon(make_config(tmp_path, vaults.mac), make_deps(tmp_path))

    daemon.run_cycle()

    status = read_status(tmp_path)
    assert status.last_poll_at is not None
    assert status.last_sync is not None
    assert status.last_sync.ok


def wait_plan(task: Task, run_id: str) -> Plan:
    step = Step(skill="ops.wait", inputs={}, outputs=[], commands=[], risk="write")
    return Plan(steps=[step], summary="Wait.", run_id=run_id)


def _current_step(folder: Path) -> int | None:
    run = read_status(folder).current_run
    return None if run is None else run.step


@needs_git
def test_status_shows_run_in_progress(tmp_path: Path, vaults: Vaults) -> None:
    config = make_config(tmp_path, vaults.mac, enabled_modules=["fake", "ops"])
    deps = make_deps(tmp_path, entry_points=[FAKE, OPS], planner=FakePlanner(wait_plan))
    daemon = build_daemon(config, deps)
    phone_push(vaults, "Agent/Inbox/wait.md", NOTE)
    daemon.run_cycle()  # planned
    task = picked()
    phone_push(vaults, task, set_fields(phone_read(vaults, task), status=TaskStatus.APPROVED))

    cycle = threading.Thread(target=daemon.run_cycle, daemon=True)
    cycle.start()
    _wait_for(lambda: any((tmp_path / "AgentOutput").glob("*/started")), timeout=30)
    # the child reports the step over a pipe and runs it at once: let the parent catch up
    _wait_for(lambda: _current_step(tmp_path) == 1, timeout=30)

    run = read_status(tmp_path).current_run
    assert run is not None
    assert (run.task_id, run.step, run.steps) == (task, 1, 1)
    (tmp_path / "AgentOutput" / run.run_id / "release").write_text("")
    cycle.join(30)

    assert not cycle.is_alive()
    assert read_status(tmp_path).current_run is None


# --- startup: stale rebase ----------------------------------------------------------------


@needs_git
def test_startup_aborts_a_stale_rebase(tmp_path: Path, vaults: Vaults) -> None:
    phone_push(vaults, "README.md", "phone\n")
    owner_commit(vaults.mac, "README.md", "mac\n")
    git(vaults.mac, "pull", "-q", "--rebase", check=False)
    daemon = build_daemon(make_config(tmp_path, vaults.mac), make_deps(tmp_path))
    assert VaultSync(vaults.mac).rebase_in_progress()

    daemon.startup()

    assert not VaultSync(vaults.mac).rebase_in_progress()
    daemon.startup()  # nothing to abort: no error


# --- run_forever ---------------------------------------------------------------------------


class CountingPoller:
    """A ``run_cycle`` source: counts cycles, runs a hook, or raises."""

    def __init__(self, hook: Callable[[int], None] = lambda n: None) -> None:
        self.cycles = 0
        self.hook = hook

    def run_cycle(self) -> CycleReport:
        self.cycles += 1
        self.hook(self.cycles)
        return CycleReport(pull=SyncResult(ok=True))


def no_rebase_sync(tmp_path: Path) -> VaultSync:
    def run(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        out = "nope-merge\nnope-apply\n" if args[0] == "rev-parse" else ""
        return subprocess.CompletedProcess(["git", *args], 0, out, "")

    return VaultSync(tmp_path, run=run)


def tracker_for(tmp_path: Path) -> StatusTracker:
    return StatusTracker(
        tmp_path / "state" / STATUS_FILE,
        lambda: datetime.now().astimezone(),
        core_version="0.1.0",
        pid=1,
        modules=[],
    )


def read_status(tmp_path: Path) -> DaemonStatus:
    return DaemonStatus.model_validate_json((tmp_path / "state" / STATUS_FILE).read_text())


def test_stopped_at_after_run_forever_returns(tmp_path: Path) -> None:
    stop = threading.Event()
    poller = CountingPoller(lambda n: stop.set())
    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=poller,
        poll_interval_s=0,
        status=tracker_for(tmp_path),
    )

    daemon.run_forever(stop)

    status = read_status(tmp_path)
    assert status.stopped_at is not None
    assert status.last_poll_at is not None
    assert not [t for t in threading.enumerate() if t.name == "claudechestra-heartbeat"]


def run_in_thread(daemon: Daemon, stop: threading.Event) -> threading.Thread:
    thread = threading.Thread(target=daemon.run_forever, args=(stop,), daemon=True)
    thread.start()
    return thread


def test_stop_during_the_wait_returns_promptly(tmp_path: Path) -> None:
    poller = CountingPoller()
    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=poller,
        poll_interval_s=30,
        status=tracker_for(tmp_path),
    )
    stop = threading.Event()
    thread = run_in_thread(daemon, stop)
    _wait_for(lambda: poller.cycles == 1)

    started = time.monotonic()
    stop.set()
    thread.join(5)

    assert not thread.is_alive()
    assert time.monotonic() - started < 1
    assert poller.cycles == 1


def test_stop_during_a_cycle_lets_it_finish_and_starts_no_other(tmp_path: Path) -> None:
    stop = threading.Event()
    finished: list[int] = []

    def hook(n: int) -> None:
        stop.set()
        time.sleep(0.05)
        finished.append(n)

    poller = CountingPoller(hook)
    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=poller,
        poll_interval_s=0,
        status=tracker_for(tmp_path),
    )

    daemon.run_forever(stop)

    assert finished == [1]


def test_a_failing_cycle_is_logged_and_the_loop_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    stop = threading.Event()

    def hook(n: int) -> None:
        if n == 1:
            raise RuntimeError("boom")
        stop.set()

    poller = CountingPoller(hook)
    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=poller,
        poll_interval_s=0,
        status=tracker_for(tmp_path),
    )

    daemon.run_forever(stop)

    assert poller.cycles == 2
    assert any("boom" in (r.exc_text or "") or r.exc_info for r in caplog.records)


class Ticker:
    """A timer that moves 1.5 s on every read: each cycle takes exactly 1.5 s."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 1.5
        return self.t


def test_summary_line_counts_cycles_and_time(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=CountingPoller(),
        poll_interval_s=0,
        status=tracker_for(tmp_path),
        timer=Ticker(),
    )

    with caplog.at_level(logging.DEBUG, logger="claudechestra.daemon"):
        daemon.run_cycle()
        daemon.run_cycle()

    lines = [r.getMessage() for r in caplog.records]
    assert lines[0] == "cycle 1 started"
    assert lines[1].startswith("cycle 1 done in 1.5s: pull=ok paused=False handled=0")
    assert lines[2] == "cycle 2 started"
    assert lines[3].startswith("cycle 2 done in 1.5s: ")
    assert [r.levelno for r in caplog.records] == [logging.DEBUG, logging.INFO] * 2


def test_run_forever_logs_the_sleep(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    stop = threading.Event()

    def stop_after_two(n: int) -> None:
        if n == 2:
            stop.set()

    daemon = Daemon(
        sync=no_rebase_sync(tmp_path),
        poller=CountingPoller(stop_after_two),
        poll_interval_s=0,
        status=tracker_for(tmp_path),
    )

    with caplog.at_level(logging.DEBUG, logger="claudechestra.daemon"):
        daemon.run_forever(stop)

    assert "sleeping 0 s" in [r.getMessage() for r in caplog.records]


def _wait_for(condition: Callable[[], bool], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


# --- logging and signals -------------------------------------------------------------------


@pytest.fixture
def clean_logging() -> Iterator[list[logging.Handler]]:
    handlers: list[logging.Handler] = []
    logger = logging.getLogger("claudechestra")
    level = logger.level
    yield handlers
    logger.setLevel(level)
    for handler in handlers:
        logger.removeHandler(handler)
        handler.close()


def test_configure_logging_writes_to_the_file(
    tmp_path: Path, clean_logging: list[logging.Handler]
) -> None:
    log_file = tmp_path / "Logs" / "claudechestra" / "core.log"

    clean_logging += configure_logging(log_file, stderr=False)
    logging.getLogger("claudechestra.test").info("hello daemon")

    assert len(clean_logging) == 1
    for handler in clean_logging:
        handler.flush()
    assert "hello daemon" in log_file.read_text()


def test_configure_logging_adds_stderr_when_asked(
    tmp_path: Path, clean_logging: list[logging.Handler]
) -> None:
    clean_logging += configure_logging(tmp_path / "core.log", stderr=True)

    assert len(clean_logging) == 2


def test_configure_logging_level(tmp_path: Path, clean_logging: list[logging.Handler]) -> None:
    logger = logging.getLogger("claudechestra")

    clean_logging += configure_logging(tmp_path / "a.log", stderr=False)
    assert logger.level == logging.INFO
    clean_logging += configure_logging(tmp_path / "b.log", stderr=False, level="DEBUG")
    assert logger.level == logging.DEBUG


def test_stop_handlers_set_the_event_and_restore() -> None:
    before = signal.getsignal(signal.SIGTERM)
    stop = threading.Event()
    restore = install_stop_handlers(stop)
    try:
        os.kill(os.getpid(), signal.SIGTERM)
        _wait_for(stop.is_set)
    finally:
        restore()

    assert signal.getsignal(signal.SIGTERM) == before


RECEIVED_SIGTERM = "received SIGTERM, stopping after the current cycle"


class ReentryProbe(logging.Handler):
    """Records how deeply ``emit`` nests; its first emit runs ``on_first_emit`` mid-write."""

    def __init__(self, on_first_emit: Callable[[], None]) -> None:
        super().__init__()
        self._on_first_emit: Callable[[], None] | None = on_first_emit
        self._depth = 0
        self.max_depth = 0
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self._depth += 1
        self.max_depth = max(self.max_depth, self._depth)
        try:
            self.messages.append(record.getMessage())
            if self._on_first_emit is not None:
                hook, self._on_first_emit = self._on_first_emit, None
                hook()
        finally:
            self._depth -= 1


class ThreadRecordingEvent(threading.Event):
    """An Event that remembers whether ``set()`` ran on the main thread."""

    def __init__(self) -> None:
        super().__init__()
        self.set_on_main_thread: list[bool] = []

    def set(self) -> None:
        self.set_on_main_thread.append(threading.current_thread() is threading.main_thread())
        super().set()


def test_a_signal_during_a_log_call_does_not_reenter_logging(
    clean_logging: list[logging.Handler],
) -> None:
    logging.getLogger("claudechestra").setLevel(logging.INFO)
    stop = threading.Event()
    restore = install_stop_handlers(stop)
    try:
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        # A second SIGTERM landing while the first one's line is being written.
        probe = ReentryProbe(lambda: handler(signal.SIGTERM, None))
        logging.getLogger("claudechestra").addHandler(probe)
        clean_logging.append(probe)
        os.kill(os.getpid(), signal.SIGTERM)
        _wait_for(stop.is_set)
    finally:
        restore()

    assert probe.max_depth == 1
    assert probe.messages.count(RECEIVED_SIGTERM) == 1


def test_the_signal_handler_does_not_set_the_event_itself() -> None:
    stop = ThreadRecordingEvent()
    restore = install_stop_handlers(stop)
    try:
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        _wait_for(stop.is_set)
    finally:
        restore()

    assert stop.set_on_main_thread == [False]


def test_two_signals_log_one_line(caplog: pytest.LogCaptureFixture) -> None:
    stop = threading.Event()
    with caplog.at_level(logging.INFO, logger="claudechestra"):
        restore = install_stop_handlers(stop)
        try:
            os.kill(os.getpid(), signal.SIGTERM)
            os.kill(os.getpid(), signal.SIGTERM)
            _wait_for(stop.is_set)
        finally:
            restore()

    assert [r.getMessage() for r in caplog.records].count(RECEIVED_SIGTERM) == 1


def test_restore_without_a_signal_stops_the_watcher(caplog: pytest.LogCaptureFixture) -> None:
    before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
    stop = threading.Event()
    with caplog.at_level(logging.INFO, logger="claudechestra"):
        install_stop_handlers(stop)()

    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)) == before
    assert not stop.is_set()
    assert caplog.records == []
    assert not [t for t in threading.enumerate() if t.name == "claudechestra-stop"]
