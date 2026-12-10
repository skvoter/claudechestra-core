"""The Phase 1 end-to-end harness: real composition root, git, runner; only the planner is fake.

Builds on the shared ``vaults`` fixture (bare remote + "mac" + "phone") from ``tests/conftest.py``.
Nothing touches the network, the Keychain, ``~/Library`` or launchd: home, log file and config
live in ``tmp_path`` and the planner is injected.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import pytest
from typer.testing import CliRunner

from claudechestra.cli import app
from claudechestra.config import load_config
from claudechestra.daemon import Daemon, RunDeps, build_daemon
from claudechestra.models import Plan, Step, Task
from claudechestra.poller import CycleReport
from tests.fakes import FakeClock, FakePlanner
from tests.gitrepo import Vaults, git
from tests.rundeps import FAKE, NOTES, OPS, make_deps, write_config

Driver = Literal["daemon", "cli"]


@dataclass
class Lifecycle:
    vaults: Vaults
    clock: FakeClock
    planner: FakePlanner
    deps: RunDeps
    output_root: Path
    task: str
    """Where the owner's ``Agent/Inbox/t.md`` lands on pickup (first number, the clock's day)."""
    _daemon: Daemon | None = field(default=None, init=False)

    @property
    def archived(self) -> str:
        """Where ``task`` goes when archived: same day folder under ``Agent/Archive``."""
        return self.task.replace("Agent/Tasks/", "Agent/Archive/", 1)

    def daemon(self) -> Daemon:
        """One long-lived daemon, like the launchd loop."""
        if self._daemon is None:
            config = load_config(self.deps.config_path, self.deps.home)
            self._daemon = build_daemon(config, self.deps)
        return self._daemon

    def cycle(self, driver: Driver = "daemon") -> CycleReport | None:
        """One poll cycle, through ``Daemon.run_cycle`` or ``claudechestra run --once``."""
        if driver == "daemon":
            return self.daemon().run_cycle()
        result = CliRunner().invoke(app, ["run", "--once"], obj=self.deps)
        assert result.exit_code == 0, result.output
        return None


def make_plan(output_root: Path) -> Callable[[Task, str], Plan]:
    """Plans by title: "Wipe" -> one destructive step; "Note" -> write a KB note;
    "Folder note" -> write a KB note into KB/notes/music projects/; "Edit" -> edit
    KB/notes/Shopping.md; "Retag" -> rename tag ideas to idea in KB/notes/A.md and
    KB/notes/B.md; anything else -> echo, then a command."""

    def plan(task: Task, run_id: str) -> Plan:
        if task.title == "Wipe":
            steps = [Step(skill="ops.wipe", inputs={}, outputs=[], commands=[], risk="destructive")]
            return Plan(steps=steps, summary="Wipe everything.", run_id=run_id)
        if task.title == "Note":
            steps = [
                Step(
                    skill="notes.write_note",
                    inputs={"title": "Live check", "body": "Hello from the agent."},
                    outputs=["KB/notes/Live check.md"],
                    commands=[],
                    risk="write",
                )
            ]
            return Plan(steps=steps, summary="Write a note.", run_id=run_id)
        if task.title == "Folder note":
            steps = [
                Step(
                    skill="notes.write_note",
                    inputs={
                        "title": "Folder check",
                        "body": "In a folder.",
                        "folder": "music projects",
                    },
                    outputs=["KB/notes/music projects/Folder check.md"],
                    commands=[],
                    risk="write",
                )
            ]
            return Plan(steps=steps, summary="Write a note in a folder.", run_id=run_id)
        if task.title == "Edit":
            edits = [
                {"op": "replace", "old_text": "- milk", "new_text": "- oat milk"},
                {"op": "add_tags", "tags": ["shopping"]},
            ]
            steps = [
                Step(
                    skill="notes.edit_note",
                    inputs={"path": "notes/Shopping.md", "edits": edits},
                    outputs=["KB/notes/Shopping.md"],
                    commands=[],
                    risk="write",
                )
            ]
            return Plan(steps=steps, summary="Edit the shopping note.", run_id=run_id)
        if task.title == "Retag":
            steps = [
                Step(
                    skill="notes.rename_tag",
                    inputs={"old": "ideas", "new": "idea", "paths": ["notes/A.md", "notes/B.md"]},
                    outputs=["KB/notes/A.md", "KB/notes/B.md"],
                    commands=[],
                    risk="write",
                )
            ]
            return Plan(steps=steps, summary="Rename tag ideas to idea.", run_id=run_id)
        steps = [
            Step(
                skill="fake.echo",
                inputs={"text": "hello"},
                outputs=[str(output_root / run_id / "echo.txt")],
                commands=[],
                risk="write",
            ),
            Step(
                skill="ops.say",
                inputs={"text": "hello"},
                outputs=[],
                commands=["echo hello"],
                risk="read",
            ),
        ]
        return Plan(steps=steps, summary="Echo hello.", run_id=run_id)

    return plan


@pytest.fixture
def e2e(tmp_path: Path, vaults: Vaults, run_logging: None) -> Lifecycle:
    # A bare repo keeps no reflog by default; turn it on to prove there is no force push.
    git(vaults.remote, "config", "core.logAllRefUpdates", "true")
    output_root = tmp_path / "AgentOutput"
    clock = FakeClock()
    planner = FakePlanner(make_plan(output_root))
    config_path = write_config(tmp_path, vaults.mac, enabled='["fake", "ops", "notes"]')
    deps = make_deps(
        tmp_path,
        config_path=config_path,
        entry_points=[FAKE, OPS, NOTES],
        clock=clock,
        planner=planner,
    )
    task = f"Agent/Tasks/{clock.now:%Y-%m-%d}/0001-20261205-2110-echo.md"
    return Lifecycle(vaults, clock, planner, deps, output_root, task)
