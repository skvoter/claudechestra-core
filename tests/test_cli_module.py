"""``claudechestra module list`` and ``module add``, with fake installs (nothing is installed)."""

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from claudechestra.cli import ModuleDeps, app
from claudechestra.process import CommandOutput
from tests.fakes import FakeCommandRunner
from tests.modules.test_loader import FAKE, OPS
from tests.rundeps import NET, make_deps, write_config

runner = CliRunner()
PYTHON = "/venv/bin/python"


def module_deps(tmp_path: Path, *outputs: CommandOutput, enabled: str = '["fake"]') -> ModuleDeps:
    write_config(tmp_path, tmp_path / "vault", enabled=enabled)
    return ModuleDeps(
        run_deps=make_deps(tmp_path, entry_points=[FAKE]),
        runner=FakeCommandRunner(*outputs),
        python=PYTHON,
        cwd=tmp_path,
    )


def listing(*modules: tuple[str, str, str, list[str]]) -> CommandOutput:
    entries = [{"id": i, "version": v, "state": s, "problems": p} for i, v, s, p in modules]
    return CommandOutput(0, json.dumps({"modules": entries, "problems": []}))


FAKE_ENABLED: tuple[str, str, str, list[str]] = ("fake", "0.3.0", "enabled", [])


def calls(deps: ModuleDeps) -> list[list[str]]:
    assert isinstance(deps.runner, FakeCommandRunner)
    return deps.runner.calls


# --- module list ------------------------------------------------------------------------------


def test_list_text(tmp_path: Path) -> None:
    deps = module_deps(tmp_path, enabled='["fake", "audio"]')
    deps = ModuleDeps(
        run_deps=make_deps(tmp_path, entry_points=[FAKE, OPS]),
        runner=deps.runner,
        python=PYTHON,
        cwd=tmp_path,
    )
    result = runner.invoke(app, ["module", "list"], obj=deps)
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        "fake 0.3.0 enabled",
        "ops 0.1.0 disabled: not listed in enabled_modules",
        "! enabled module 'audio' is not installed",
    ]


def test_list_json(tmp_path: Path) -> None:
    result = runner.invoke(app, ["module", "list", "--json"], obj=module_deps(tmp_path))
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "modules": [
            {
                "id": "fake",
                "version": "0.3.0",
                "state": "enabled",
                "problems": [],
                "unavailable": {},
                "network": {},
            }
        ],
        "problems": [],
    }


def test_list_with_bad_config_exits_one(tmp_path: Path) -> None:
    deps = module_deps(tmp_path)
    (tmp_path / "config.toml").write_text("vault = \n")
    result = runner.invoke(app, ["module", "list"], obj=deps)
    assert result.exit_code == 1


def test_list_uses_config_option(tmp_path: Path) -> None:
    deps = module_deps(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    config = write_config(other, tmp_path / "vault", enabled="[]")
    result = runner.invoke(app, ["module", "list", "--config", str(config)], obj=deps)
    assert result.output.splitlines() == ["fake 0.3.0 disabled: not listed in enabled_modules"]


# --- module add -------------------------------------------------------------------------------


def test_add_asks_first_and_no_aborts(tmp_path: Path) -> None:
    deps = module_deps(tmp_path)
    result = runner.invoke(app, ["module", "add", "github:a/b"], obj=deps, input="n\n")
    assert result.exit_code == 1
    assert "Only install repos you have read" in result.output
    assert calls(deps) == []


def test_add_installs_checks_and_prints_next_steps(tmp_path: Path) -> None:
    after = listing(FAKE_ENABLED, ("audio", "0.1.0", "disabled", ["not listed in enabled_modules"]))
    deps = module_deps(tmp_path, CommandOutput(0, "Installed 1 package"), after)
    result = runner.invoke(app, ["module", "add", "github:a/b@v0.1.0", "--yes"], obj=deps)

    assert result.exit_code == 0, result.output
    config = str(tmp_path / "config.toml")
    assert calls(deps) == [
        ["uv", "pip", "install", "--python", PYTHON, "git+https://github.com/a/b@v0.1.0"],
        [PYTHON, "-m", "claudechestra", "module", "list", "--json", "--config", config],
    ]
    assert "Installed audio 0.1.0 (disabled: not listed in enabled_modules)" in result.output
    assert '"audio"' in result.output
    assert "enabled_modules" in result.output
    assert "claudechestra doctor" in result.output
    assert "restart" in result.output


def test_add_already_enabled_skips_the_enable_hint(tmp_path: Path) -> None:
    after = listing(FAKE_ENABLED, ("audio", "0.1.0", "enabled", []))
    deps = module_deps(tmp_path, CommandOutput(0, ""), after, enabled='["fake", "audio"]')
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 0, result.output
    assert "Installed audio 0.1.0 (enabled)" in result.output
    assert "enabled_modules" not in result.output


def test_add_path_source_installs_editable(tmp_path: Path) -> None:
    project = tmp_path / "mod"
    project.mkdir()
    (project / "pyproject.toml").write_text("")
    after = listing(FAKE_ENABLED, ("audio", "0.1.0", "disabled", ["not listed in enabled_modules"]))
    deps = module_deps(tmp_path, CommandOutput(0, ""), after)
    result = runner.invoke(app, ["module", "add", "path:mod", "--yes"], obj=deps)
    assert result.exit_code == 0, result.output
    assert calls(deps)[0] == ["uv", "pip", "install", "--python", PYTHON, "-e", str(project)]


def test_add_uv_failure_exits_one_with_output(tmp_path: Path) -> None:
    deps = module_deps(tmp_path, CommandOutput(1, "error: repository not found"))
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 1
    assert "repository not found" in result.output
    assert len(calls(deps)) == 1


def test_add_missing_uv_hints_install(tmp_path: Path) -> None:
    deps = module_deps(tmp_path, CommandOutput(127, "uv: command not found"))
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 1
    assert "brew install uv" in result.output


def test_add_invalid_module_exits_one(tmp_path: Path) -> None:
    after = listing(FAKE_ENABLED, ("audio", "0.1.0", "invalid", ["core range >=0.2 not met"]))
    deps = module_deps(tmp_path, CommandOutput(0, ""), after)
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 1
    assert "audio 0.1.0 is invalid: core range >=0.2 not met" in result.output


def test_add_nothing_new_lists_modules(tmp_path: Path) -> None:
    deps = module_deps(tmp_path, CommandOutput(0, ""), listing(FAKE_ENABLED))
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 0, result.output
    assert "No new or updated module found" in result.output
    assert "fake 0.3.0 enabled" in result.output


def test_add_unreadable_check_exits_one(tmp_path: Path) -> None:
    deps = module_deps(tmp_path, CommandOutput(0, ""), CommandOutput(1, "Traceback: boom"))
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 1
    assert "boom" in result.output


@pytest.mark.parametrize("source", ["a/b", "github:a", "path:missing"])
def test_add_bad_source_is_a_usage_error(tmp_path: Path, source: str) -> None:
    deps = module_deps(tmp_path)
    result = runner.invoke(app, ["module", "add", source, "--yes"], obj=deps)
    assert result.exit_code == 2
    assert calls(deps) == []


def test_module_deps_from_environment_uses_this_python() -> None:
    deps = ModuleDeps.from_environment()
    assert deps.python == sys.executable
    assert deps.cwd == Path.cwd()


def test_add_disabled_for_a_missing_tool_hints_the_tool_not_enabling(tmp_path: Path) -> None:
    problem = "missing system tool: ffmpeg"
    after = listing(FAKE_ENABLED, ("audio", "0.1.0", "disabled", [problem]))
    deps = module_deps(tmp_path, CommandOutput(0, ""), after, enabled='["fake", "audio"]')
    result = runner.invoke(app, ["module", "add", "github:a/b", "--yes"], obj=deps)
    assert result.exit_code == 0, result.output
    assert f"Installed audio 0.1.0 (disabled: {problem})" in result.output
    assert "enabled_modules" not in result.output


# --- per-skill requirements and network (task 044) ----------------------------------------------


def net_deps(tmp_path: Path) -> ModuleDeps:
    deps = module_deps(tmp_path, enabled='["net"]')
    return replace(deps, run_deps=make_deps(tmp_path, entry_points=[NET]))


def test_list_text_names_unavailable_and_network_skills(tmp_path: Path) -> None:
    result = runner.invoke(app, ["module", "list"], obj=net_deps(tmp_path))
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        "net 0.2.0 enabled",
        "  skill net.fetch unavailable: missing system tool net-tool",
        "  skill net.peek network: example.com",
        "  skill net.fetch network: youtube.com, googlevideo.com",
    ]


def test_list_json_carries_unavailable_and_network(tmp_path: Path) -> None:
    result = runner.invoke(app, ["module", "list", "--json"], obj=net_deps(tmp_path))
    (module,) = json.loads(result.output)["modules"]
    assert module["unavailable"] == {"net.fetch": "missing system tool net-tool"}
    assert module["network"] == {
        "net.peek": ["example.com"],
        "net.fetch": ["youtube.com", "googlevideo.com"],
    }
