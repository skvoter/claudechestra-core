"""Helpers for tests that drive real git repos."""

import subprocess
from dataclasses import dataclass
from pathlib import Path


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
