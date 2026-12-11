"""Shared setup for tests that build the daemon or call `claudechestra run`/`doctor`."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from importlib.metadata import EntryPoint
from pathlib import Path

from claudechestra.config import CoreConfig
from claudechestra.daemon import RunDeps
from claudechestra.models import Plan, Step, Task
from claudechestra.modules.loader import ENTRY_POINT_GROUP, Which
from claudechestra.secrets import ANTHROPIC_API_KEY
from tests.fakes import FakeNamer, FakePlanner, FakeSecretStore

FAKE = EntryPoint(name="fake", value="tests.fake_module:module", group=ENTRY_POINT_GROUP)
OPS = EntryPoint(name="ops", value="tests.fake_module_ops:module", group=ENTRY_POINT_GROUP)
NET = EntryPoint(name="net", value="tests.fake_module_net:module", group=ENTRY_POINT_GROUP)
NOTES = EntryPoint(name="notes", value="claudechestra.notes:module", group=ENTRY_POINT_GROUP)
"""The built-in module, pinned like the fakes so tests don't depend on the installed env."""
KEY = "sk-ant-daemon-test-secret"
NOTE = (
    "---\nstatus: new\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n# Echo\n\nEcho hello.\n"
)


def picked(n: int = 1) -> str:
    """Id of the n-th ``NOTE`` picked up today by a daemon from ``make_deps`` (slug ``echo``)."""
    return f"Agent/Tasks/{datetime.now():%Y-%m-%d}/{n:04d}-20261205-2110-echo.md"


def which_from(found: Mapping[str, str]) -> Which:
    """A `shutil.which` stand-in that finds exactly the given tools."""
    return dict(found).get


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


def make_config(tmp_path: Path, vault: Path, **kw: object) -> CoreConfig:
    music = tmp_path / "Music"
    music.mkdir(exist_ok=True)
    data: dict[str, object] = {
        "vault": vault,
        "output_root": tmp_path / "AgentOutput",
        "allowed_inputs": [music],
        "enabled_modules": ["fake"],
        "state_dir": tmp_path / "state",
        **kw,
    }
    return CoreConfig.model_validate(data)


def write_config(tmp_path: Path, vault: Path, *, enabled: str = '["fake"]') -> Path:
    inputs = tmp_path / "Music"
    output = tmp_path / "AgentOutput"
    inputs.mkdir(exist_ok=True)
    output.mkdir(exist_ok=True)
    path = tmp_path / "config.toml"
    path.write_text(
        f'vault = "{vault}"\n'
        f'output_root = "{output}"\n'
        f'allowed_inputs = ["{inputs}"]\n'
        f"enabled_modules = {enabled}\n"
    )
    return path


def make_deps(tmp_path: Path, **kw: object) -> RunDeps:
    """`RunDeps` that never touch the Keychain, `~/Library` or the real planner."""
    deps = RunDeps(
        config_path=tmp_path / "config.toml",
        home=tmp_path,
        secrets=FakeSecretStore({ANTHROPIC_API_KEY: KEY}),
        entry_points=[FAKE],
        env={},
        which=which_from({"fake-tool": "/opt/bin/fake-tool"}),
        planner=FakePlanner(echo_plan),
        namer=FakeNamer("echo"),
        log_file=tmp_path / "logs" / "core.log",
    )
    return replace(deps, **kw)  # type: ignore[arg-type]
