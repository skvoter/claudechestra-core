"""Helpers for tests that drive real git repos."""

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

GIT = shutil.which("git")
needs_git = pytest.mark.skipif(GIT is None, reason="git not installed")


def git(repo: Path, *args: str, check: bool = True) -> str:
    """Run git in `repo` and return stdout without trailing whitespace."""
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc.stdout.rstrip()


def write(repo: Path, rel: str, text: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def owner_commit(repo: Path, rel: str, text: str, message: str = "owner edit") -> None:
    """Commit a change the way the owner would (not through VaultSync)."""
    write(repo, rel, text)
    git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "-m", message)


@dataclass(frozen=True)
class Vaults:
    remote: Path
    mac: Path
    phone: Path


def phone_push(vaults: Vaults, rel: str, text: str, message: str = "phone edit") -> None:
    """The owner edits ``rel`` on the phone and pushes."""
    git(vaults.phone, "pull", "-q", "--rebase")
    owner_commit(vaults.phone, rel, text, message)
    git(vaults.phone, "push", "-q")


def phone_remove(vaults: Vaults, rel: str, message: str = "phone delete") -> None:
    """The owner deletes ``rel`` on the phone and pushes."""
    git(vaults.phone, "pull", "-q", "--rebase")
    git(vaults.phone, "rm", "-q", "--", rel)
    git(vaults.phone, "commit", "-q", "-m", message)
    git(vaults.phone, "push", "-q")


def phone_read(vaults: Vaults, rel: str) -> str:
    """Pull on the phone and read ``rel``."""
    git(vaults.phone, "pull", "-q", "--rebase")
    return (vaults.phone / rel).read_text()
