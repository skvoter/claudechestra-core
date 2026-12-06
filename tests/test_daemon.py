"""The composition root and the daemon loop, on real git repos with the fake module."""

import logging
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from claudechestra.config import CoreConfig
from claudechestra.daemon import (
    Daemon,
    RunDeps,
    build_daemon,
    configure_logging,
    install_stop_handlers,
)
from claudechestra.models import Plan, Step, Task, TaskStatus
from claudechestra.modules.loader import ENTRY_POINT_GROUP, Which
from claudechestra.orchestrator import INTERRUPTED_MESSAGE
from claudechestra.planner.claude import PlanningError
from claudechestra.poller import CycleReport
from claudechestra.secrets import ANTHROPIC_API_KEY
from claudechestra.vault.git import SyncResult, VaultSync
from claudechestra.vault.note import set_fields
from tests.fakes import FakePlanner, FakeSecretStore
from tests.gitrepo import Vaults, git, owner_commit

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git not installed")

FAKE = EntryPoint(name="fake", value="tests.fake_module:module", group=ENTRY_POINT_GROUP)
KEY = "sk-ant-daemon-test-secret"
NOTE = (
    "---\nstatus: new\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n# Echo\n\nEcho hello.\n"
)


def echo_plan(task: Task, run_id: str) -> Plan:
    return Plan(
        steps=[
            Step(
                skill="fake.echo",
                inputs={"text": "hello"},
                outputs=[f"/out/{run_id}/echo.txt"],
                commands=[],
                risk="write",
            )
        ],
        summary="Echo hello.",
        run_id=run_id,
    )


def which_from(found: dict[str, str]) -> Which:
    return found.get


def make_config(tmp_path: Path, vault: Path, **kw: object) -> CoreConfig:
    music = tmp_path / "Music"
    music.mkdir(exist_ok=True)
    data: dict[str, object] = {
        "vault": vault,
        "output_root": tmp_path / "AgentOutput",
        "allowed_inputs": [music],
        "enabled_modules": ["fake"],
        **kw,
    }
    return CoreConfig.model_validate(data)


def make_deps(tmp_path: Path, **kw: object) -> RunDeps:
    deps = RunDeps(
        config_path=tmp_path / "config.toml",
        home=tmp_path,
        secrets=FakeSecretStore({ANTHROPIC_API_KEY: KEY}),
        entry_points=[FAKE],
        env={},
        which=which_from({"fake-tool": "/opt/bin/fake-tool"}),
        planner=FakePlanner(echo_plan),
        log_file=tmp_path / "logs" / "core.log",
    )
    return replace(deps, **kw)  # type: ignore[arg-type]


def phone_push(vaults: Vaults, rel: str, text: str, message: str = "phone edit") -> None:
    git(vaults.phone, "pull", "-q", "--rebase")
    owner_commit(vaults.phone, rel, text, message)
    git(vaults.phone, "push", "-q")


def phone_read(vaults: Vaults, rel: str) -> str:
    git(vaults.phone, "pull", "-q", "--rebase")
    return (vaults.phone / rel).read_text()


# --- build_daemon: every component wired -------------------------------------------------


@needs_git
def test_daemon_plans_runs_and_commits_logs_and_kb_notes(tmp_path: Path, vaults: Vaults) -> None:
    config = make_config(tmp_path, vaults.mac)
    daemon = build_daemon(config, make_deps(tmp_path))
    phone_push(vaults, "Agent/Inbox/echo.md", NOTE)

    first = daemon.run_cycle()

    assert first.handled == ("Agent/Tasks/echo.md",)
    planned = phone_read(vaults, "Agent/Tasks/echo.md")
    assert "status: planned" in planned
    assert "fake.echo" in planned

    phone_push(vaults, "Agent/Tasks/echo.md", set_fields(planned, status=TaskStatus.APPROVED), "ok")
    second = daemon.run_cycle()

    assert second.push is not None
    assert second.push.ok
    done = phone_read(vaults, "Agent/Tasks/echo.md")
    assert "status: done" in done
    run_id = next(
        line.split(":", 1)[1].strip() for line in done.splitlines() if line.startswith("run_id:")
    )
    # Run log and the KB note the skill wrote are committed by the agent and on the remote.
    log_rel = f"Agent/Logs/{run_id}.md"
    assert (vaults.phone / log_rel).exists()
    assert (vaults.phone / "KB/fake/echo.md").read_text() == "hello\n"
    authors = git(vaults.phone, "log", "--format=%an", "--", log_rel, "KB/fake/echo.md")
    assert set(authors.splitlines()) == {"agent"}
    assert (tmp_path / "AgentOutput" / run_id / "echo.txt").read_text() == "hello"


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


def run_in_thread(daemon: Daemon, stop: threading.Event) -> threading.Thread:
    thread = threading.Thread(target=daemon.run_forever, args=(stop,), daemon=True)
    thread.start()
    return thread


def test_stop_during_the_wait_returns_promptly(tmp_path: Path) -> None:
    poller = CountingPoller()
    daemon = Daemon(sync=no_rebase_sync(tmp_path), poller=poller, poll_interval_s=30)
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
    daemon = Daemon(sync=no_rebase_sync(tmp_path), poller=poller, poll_interval_s=0)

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
    daemon = Daemon(sync=no_rebase_sync(tmp_path), poller=poller, poll_interval_s=0)

    daemon.run_forever(stop)

    assert poller.cycles == 2
    assert any("boom" in (r.exc_text or "") or r.exc_info for r in caplog.records)


def _wait_for(condition: Callable[[], bool], timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)


# --- logging and signals -------------------------------------------------------------------


@pytest.fixture
def clean_logging() -> Iterator[list[logging.Handler]]:
    handlers: list[logging.Handler] = []
    yield handlers
    logger = logging.getLogger("claudechestra")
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
