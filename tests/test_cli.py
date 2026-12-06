import json
from dataclasses import replace
from pathlib import Path

from typer.testing import CliRunner

from claudechestra import __version__
from claudechestra.cli import app
from tests.fakes import FakeSecretStore
from tests.gitrepo import Vaults
from tests.test_doctor import KEY, healthy_deps, needs_git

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
