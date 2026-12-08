import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.gitrepo import Vaults, git, owner_commit


@pytest.fixture
def vaults(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Vaults:
    """A bare remote with two clones: "mac" (where the agent runs) and "phone"."""
    # Isolate from the user's git config (signing, hooks, pull.rebase, ...).
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(var, raising=False)

    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))

    seed = tmp_path / "seed"
    git(tmp_path, "init", "-q", "-b", "main", str(seed))
    _identify(seed, "owner")
    (seed / "Agent" / "Tasks").mkdir(parents=True)
    (seed / "Agent" / "Tasks" / ".gitkeep").write_text("")
    (seed / "KB").mkdir()
    (seed / "KB" / "notes.md").write_text("owner notes\n")
    owner_commit(seed, "README.md", "vault\n", "initial")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", str(remote), "main")

    clones = []
    for name in ("mac", "phone"):
        clone = tmp_path / name
        git(tmp_path, "clone", "-q", str(remote), str(clone))
        _identify(clone, "owner")
        clones.append(clone)
    return Vaults(remote=remote, mac=clones[0], phone=clones[1])


def _identify(repo: Path, name: str) -> None:
    git(repo, "config", "user.name", name)
    git(repo, "config", "user.email", f"{name}@example.com")


@pytest.fixture
def run_logging() -> Iterator[None]:
    """`run` adds handlers to the `claudechestra` logger and sets its level; undo both."""
    logger = logging.getLogger("claudechestra")
    before, level = list(logger.handlers), logger.level
    yield
    logger.setLevel(level)
    for handler in logger.handlers[:]:
        if handler not in before:
            logger.removeHandler(handler)
            handler.close()
