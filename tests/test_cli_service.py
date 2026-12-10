"""``claudechestra service install`` and ``service uninstall``, with a fake ``launchctl``."""

import os
import plistlib
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from claudechestra.cli import ServiceDeps, app
from claudechestra.process import CommandOutput
from tests.fakes import FakeCommandRunner, FakeSecretStore
from tests.gitrepo import Vaults, needs_git
from tests.test_doctor import healthy_deps

runner = CliRunner()
PYTHON = "/venv/bin/python"
UID = 501
LOADED = CommandOutput(0, "state = running")
NOT_LOADED = CommandOutput(113, "Could not find service")
OK = CommandOutput(0, "")


def service_deps(tmp_path: Path, vaults: Vaults, *outputs: CommandOutput) -> ServiceDeps:
    return ServiceDeps(
        doctor=healthy_deps(tmp_path, vaults),
        runner=FakeCommandRunner(*outputs),
        python=PYTHON,
        uid=UID,
    )


def calls(deps: ServiceDeps) -> list[list[str]]:
    assert isinstance(deps.runner, FakeCommandRunner)
    return deps.runner.calls


def plist_path(tmp_path: Path) -> Path:
    return tmp_path / "Library/LaunchAgents/com.claudechestra.core.plist"


@needs_git
def test_print_outputs_plist_and_calls_nothing(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults)

    result = runner.invoke(app, ["service", "install", "--print"], obj=deps)

    assert result.exit_code == 0, result.output
    data = plistlib.loads(result.stdout.encode())
    assert data["ProgramArguments"] == [
        PYTHON,
        "-m",
        "claudechestra",
        "run",
        "--config",
        str(deps.doctor.config_path),
    ]
    assert calls(deps) == []
    assert not plist_path(tmp_path).exists()


@needs_git
def test_install_writes_plist_and_prints_paths_and_hints(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults, NOT_LOADED, OK)

    result = runner.invoke(app, ["service", "install"], obj=deps)

    assert result.exit_code == 0, result.output
    plist = plist_path(tmp_path)
    assert calls(deps)[-1] == ["launchctl", "bootstrap", f"gui/{UID}", str(plist)]
    assert plist.is_file()
    assert f"Installed com.claudechestra.core: {plist}" in result.output
    assert str(tmp_path / "Library/Logs/claudechestra/core.log") in result.output
    assert str(tmp_path / "Library/Logs/claudechestra/launchd.log") in result.output
    assert "Agent/STOP.md" in result.output
    assert f"launchctl kickstart -k gui/{UID}/com.claudechestra.core" in result.output
    assert "claudechestra service uninstall" in result.output


@needs_git
def test_install_doctor_failure_exits_one(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults)
    deps = replace(deps, doctor=replace(deps.doctor, secrets=FakeSecretStore()))

    result = runner.invoke(app, ["service", "install"], obj=deps)

    assert result.exit_code == 1
    assert "✗ anthropic api key" in result.output
    assert "fix these first, or use --force" in result.output
    assert calls(deps) == []
    assert not plist_path(tmp_path).exists()


@needs_git
def test_install_force_skips_doctor(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults, NOT_LOADED, OK)
    deps = replace(deps, doctor=replace(deps.doctor, secrets=FakeSecretStore()))

    result = runner.invoke(app, ["service", "install", "--force"], obj=deps)

    assert result.exit_code == 0, result.output
    assert "Installed" in result.output
    assert plist_path(tmp_path).is_file()


@needs_git
def test_install_missing_config_exits_one(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults)
    missing = tmp_path / "none.toml"

    for extra in ([], ["--print"], ["--force"]):
        result = runner.invoke(
            app, ["service", "install", "--config", str(missing), *extra], obj=deps
        )
        assert result.exit_code == 1
        assert f"config not found: {missing}" in result.output
    assert calls(deps) == []


@needs_git
def test_install_twice_reports_unchanged(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults, NOT_LOADED, OK, LOADED)

    first = runner.invoke(app, ["service", "install"], obj=deps)
    second = runner.invoke(app, ["service", "install"], obj=deps)

    assert first.exit_code == 0, first.output
    assert second.exit_code == 0, second.output
    assert "already installed and loaded; nothing changed" in second.output
    assert "kickstart -k" in second.output


@needs_git
def test_install_reports_update_and_load(tmp_path: Path, vaults: Vaults) -> None:
    plist = plist_path(tmp_path)
    plist.parent.mkdir(parents=True)
    plist.write_bytes(b"<plist>old</plist>")
    deps = service_deps(tmp_path, vaults, LOADED, OK, NOT_LOADED, OK, NOT_LOADED, OK)

    updated = runner.invoke(app, ["service", "install"], obj=deps)
    loaded = runner.invoke(app, ["service", "install"], obj=deps)

    assert updated.exit_code == 0, updated.output
    assert f"Updated com.claudechestra.core: {plist}" in updated.output
    assert loaded.exit_code == 0, loaded.output
    assert f"Loaded com.claudechestra.core: {plist}" in loaded.output


@needs_git
def test_install_launchctl_failure_exits_one(tmp_path: Path, vaults: Vaults) -> None:
    failed = CommandOutput(5, "Bootstrap failed: 5: Input/output error")
    deps = service_deps(tmp_path, vaults, NOT_LOADED, failed)

    result = runner.invoke(app, ["service", "install"], obj=deps)

    assert result.exit_code == 1
    assert "Bootstrap failed: 5" in result.stderr
    assert f"launchctl failed; plist: {plist_path(tmp_path)}" in result.stderr


@needs_git
def test_install_relative_config_is_made_absolute(
    tmp_path: Path, vaults: Vaults, monkeypatch: pytest.MonkeyPatch
) -> None:
    deps = service_deps(tmp_path, vaults, NOT_LOADED, OK)
    config = deps.doctor.config_path
    monkeypatch.chdir(config.parent)

    result = runner.invoke(app, ["service", "install", "--config", config.name], obj=deps)

    assert result.exit_code == 0, result.output
    data = plistlib.loads(plist_path(tmp_path).read_bytes())
    assert data["ProgramArguments"][-1] == str(config)


@needs_git
def test_uninstall_twice(tmp_path: Path, vaults: Vaults) -> None:
    plist = plist_path(tmp_path)
    plist.parent.mkdir(parents=True)
    plist.write_bytes(b"<plist/>")
    deps = service_deps(tmp_path, vaults, LOADED, OK, NOT_LOADED, NOT_LOADED)

    first = runner.invoke(app, ["service", "uninstall"], obj=deps)
    second = runner.invoke(app, ["service", "uninstall"], obj=deps)

    assert first.exit_code == 0, first.output
    assert f"Removed com.claudechestra.core: {plist}" in first.output
    assert not plist.exists()
    assert second.exit_code == 0, second.output
    assert "com.claudechestra.core is not installed" in second.output


@needs_git
def test_uninstall_failure_exits_one(tmp_path: Path, vaults: Vaults) -> None:
    deps = service_deps(tmp_path, vaults, LOADED, CommandOutput(1, "Boot-out failed: 9"))

    result = runner.invoke(app, ["service", "uninstall"], obj=deps)

    assert result.exit_code == 1
    assert "Boot-out failed: 9" in result.stderr
    assert "launchctl bootout failed" in result.stderr


def test_service_without_subcommand_shows_help() -> None:
    result = runner.invoke(app, ["service"])

    assert "install" in result.output
    assert "uninstall" in result.output


def test_from_environment_uses_this_interpreter() -> None:
    deps = ServiceDeps.from_environment()

    assert deps.python == sys.executable
    assert deps.uid == os.getuid()
