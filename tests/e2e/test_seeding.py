"""Starter notes end to end: real daemon, git vault with a bare remote and a phone clone.

The ``seed`` test module ships ``kb_seed/``; the daemon copies it into ``KB/seed/`` in the
first cycle, commits it as the agent and never brings back what the owner changed or deleted.
"""

from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from claudechestra.config import load_config
from claudechestra.daemon import RunDeps, build_daemon
from claudechestra.modules.loader import ENTRY_POINT_GROUP
from tests.e2e.test_lifecycle import agent_paths
from tests.gitrepo import Vaults, git, owner_commit
from tests.rundeps import FAKE, make_deps, write_config

SEED = EntryPoint(name="seed", value="tests.seed_module:module", group=ENTRY_POINT_GROUP)
TARGETS = "KB/seed/Loudness targets.md"
PRESETS = "KB/seed/presets/Export presets.md"


def deps_for(tmp_path: Path, vaults: Vaults, enabled: str) -> RunDeps:
    config_path = write_config(tmp_path, vaults.mac, enabled=enabled)
    return make_deps(tmp_path, config_path=config_path, entry_points=[FAKE, SEED])


def start_and_cycle(deps: RunDeps) -> None:
    """A daemon (re)start followed by one poll cycle."""
    daemon = build_daemon(load_config(deps.config_path, deps.home), deps)
    daemon.startup()
    daemon.run_cycle()


def on_remote(vaults: Vaults, path: str) -> str | None:
    text = git(vaults.remote, "show", f"main:{path}", check=False)
    return text or None


@pytest.fixture
def deps(tmp_path: Path, vaults: Vaults, run_logging: None) -> RunDeps:
    return deps_for(tmp_path, vaults, '["seed"]')


def test_first_cycle_commits_starter_notes_once(deps: RunDeps, vaults: Vaults) -> None:
    start_and_cycle(deps)

    assert on_remote(vaults, TARGETS) is not None
    assert on_remote(vaults, PRESETS) == "# Export presets\n\nwav24"
    subject = git(vaults.remote, "log", "-1", "--format=%s", "main").strip()
    assert subject == "agent: seeded KB/seed/ (2 notes)"
    assert agent_paths(vaults.remote, {"seed"}) == {TARGETS, PRESETS}

    commits = git(vaults.remote, "rev-list", "--count", "main")
    start_and_cycle(deps)  # a restart
    assert git(vaults.remote, "rev-list", "--count", "main") == commits


def test_owner_edits_and_deletes_are_kept_across_restarts(deps: RunDeps, vaults: Vaults) -> None:
    start_and_cycle(deps)
    git(vaults.phone, "pull", "-q", "--rebase")
    owner_commit(vaults.phone, TARGETS, "# My targets\n", "owner: my targets")
    git(vaults.phone, "rm", "-q", "--", PRESETS)
    git(vaults.phone, "commit", "-q", "-m", "owner: delete presets")
    git(vaults.phone, "push", "-q")

    start_and_cycle(deps)

    assert on_remote(vaults, TARGETS) == "# My targets"
    assert on_remote(vaults, PRESETS) is None
    assert not (vaults.mac / PRESETS).exists()


def test_owner_note_already_there_is_not_overwritten(deps: RunDeps, vaults: Vaults) -> None:
    git(vaults.phone, "pull", "-q", "--rebase")
    owner_commit(vaults.phone, TARGETS, "# Mine first\n", "owner: targets before install")
    git(vaults.phone, "push", "-q")

    start_and_cycle(deps)

    assert on_remote(vaults, TARGETS) == "# Mine first"
    assert on_remote(vaults, PRESETS) is not None


def test_disabled_module_seeds_nothing(tmp_path: Path, vaults: Vaults, run_logging: None) -> None:
    start_and_cycle(deps_for(tmp_path, vaults, '["fake"]'))
    assert on_remote(vaults, TARGETS) is None
    assert not (vaults.mac / "KB/seed").exists()
