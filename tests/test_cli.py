import json
import os
import signal
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from claudechestra import __version__
from claudechestra.cli import app
from claudechestra.config import default_config_path
from claudechestra.daemon import LOG_FILE, RunDeps
from tests.fakes import FakeSecretStore
from tests.gitrepo import Vaults, git, needs_git, owner_commit
from tests.rundeps import KEY as DAEMON_KEY
from tests.rundeps import NOTE, make_deps, picked, write_config
from tests.test_doctor import KEY, healthy_deps

runner = CliRunner()


def test_version_flag_prints_version() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"claudechestra {__version__}"


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])

    assert result.exit_code == 0
    assert "Usage" in result.output


@needs_git
def test_doctor_healthy_exits_zero(tmp_path: Path, vaults: Vaults) -> None:
    result = runner.invoke(app, ["doctor"], obj=healthy_deps(tmp_path, vaults))

    assert result.exit_code == 0, result.output
    lines = result.output.strip().splitlines()
    assert all(line.startswith("✓") for line in lines[:-1])
    assert lines[-1] == "all checks passed"
    assert KEY not in result.output


@needs_git
def test_doctor_missing_key_exits_one(tmp_path: Path, vaults: Vaults) -> None:
    deps = replace(healthy_deps(tmp_path, vaults), secrets=FakeSecretStore())

    result = runner.invoke(app, ["doctor"], obj=deps)

    assert result.exit_code == 1
    assert "✗ anthropic api key" in result.output
    assert "keyring set claudechestra anthropic_api_key" in result.output


@needs_git
def test_doctor_json(tmp_path: Path, vaults: Vaults) -> None:
    result = runner.invoke(app, ["doctor", "--json"], obj=healthy_deps(tmp_path, vaults))

    assert result.exit_code == 0
    data = json.loads(result.output)
    assert {item["status"] for item in data} == {"ok"}
    assert {"name", "status", "detail", "hint"} <= data[0].keys()


@needs_git
def test_doctor_config_option_overrides_the_path(tmp_path: Path, vaults: Vaults) -> None:
    missing = tmp_path / "elsewhere.toml"

    result = runner.invoke(
        app, ["doctor", "--config", str(missing)], obj=healthy_deps(tmp_path, vaults)
    )

    assert result.exit_code == 1
    assert "✗ config" in result.output
    assert str(missing) in result.output


# --- run ---------------------------------------------------------------------------------


def run_deps(tmp_path: Path, vaults: Vaults, **kw: object) -> RunDeps:
    config = write_config(tmp_path, vaults.mac)
    return replace(make_deps(tmp_path, config_path=config), **kw)  # type: ignore[arg-type]


@needs_git
@pytest.mark.usefixtures("run_logging")
def test_run_once_plans_a_task_and_exits_zero(tmp_path: Path, vaults: Vaults) -> None:
    deps = run_deps(tmp_path, vaults)
    owner_commit(vaults.phone, "Agent/Inbox/echo.md", NOTE)
    git(vaults.phone, "push", "-q")

    result = runner.invoke(app, ["run", "--once"], obj=deps)

    assert result.exit_code == 0, result.output
    assert "status: planned" in (vaults.mac / picked()).read_text()
    log_text = deps.resolved_log_file().read_text()
    assert "cycle 1 done in" in log_text
    assert " DEBUG " not in log_text
    assert DAEMON_KEY not in log_text
    assert DAEMON_KEY not in result.output


@needs_git
@pytest.mark.usefixtures("run_logging")
def test_run_once_with_debug_level_writes_debug_lines(tmp_path: Path, vaults: Vaults) -> None:
    deps = run_deps(tmp_path, vaults)
    with deps.config_path.open("a") as f:
        f.write('log_level = "DEBUG"\n')

    result = runner.invoke(app, ["run", "--once"], obj=deps)

    assert result.exit_code == 0, result.output
    log_text = deps.resolved_log_file().read_text()
    assert " DEBUG claudechestra.daemon: cycle 1 started" in log_text
    assert " DEBUG claudechestra.poller: poll: 0 tasks" in log_text


@needs_git
@pytest.mark.usefixtures("run_logging")
def test_run_config_option_overrides_the_path(tmp_path: Path, vaults: Vaults) -> None:
    other = tmp_path / "other"
    other.mkdir()
    config = write_config(other, vaults.mac)
    deps = run_deps(tmp_path, vaults, config_path=tmp_path / "missing.toml")

    result = runner.invoke(app, ["run", "--once", "--config", str(config)], obj=deps)

    assert result.exit_code == 0, result.output


@pytest.mark.usefixtures("run_logging")
def test_run_missing_config_exits_one(tmp_path: Path) -> None:
    missing = tmp_path / "missing.toml"
    deps = make_deps(tmp_path, config_path=missing)

    result = runner.invoke(app, ["run", "--once"], obj=deps)

    assert result.exit_code == 1
    assert str(missing) in result.output
    assert "Traceback" not in result.output


@needs_git
@pytest.mark.usefixtures("run_logging")
def test_run_missing_key_exits_one_with_hint(tmp_path: Path, vaults: Vaults) -> None:
    deps = run_deps(tmp_path, vaults, planner=None, secrets=FakeSecretStore())

    result = runner.invoke(app, ["run", "--once"], obj=deps)

    assert result.exit_code == 1
    assert "Keychain" in result.output
    assert "cannot start" in deps.resolved_log_file().read_text()


@needs_git
@pytest.mark.usefixtures("run_logging")
def test_run_loops_until_sigterm_then_exits_zero(tmp_path: Path, vaults: Vaults) -> None:
    deps = run_deps(tmp_path, vaults)
    before = signal.getsignal(signal.SIGTERM)
    timer = threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGTERM))
    timer.start()
    try:
        result = runner.invoke(app, ["run"], obj=deps)
    finally:
        timer.cancel()

    assert result.exit_code == 0, result.output
    log_text = deps.resolved_log_file().read_text()
    assert log_text.count("received SIGTERM") == 1
    assert log_text.index("received SIGTERM") < log_text.index("daemon stopped")
    assert signal.getsignal(signal.SIGTERM) == before


def test_run_deps_from_environment_takes_a_config_path(tmp_path: Path) -> None:
    deps = RunDeps.from_environment(tmp_path / "c.toml")

    assert deps.config_path == tmp_path / "c.toml"
    assert deps.resolved_log_file() == Path.home() / LOG_FILE
    assert RunDeps.from_environment().config_path == default_config_path(Path.home())
