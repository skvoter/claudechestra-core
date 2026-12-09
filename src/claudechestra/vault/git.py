"""Vault git sync: pull with rebase, commit as the agent under allowed prefixes, push.

Safety rules (see specs/safety.md): the agent commits only under `allowed_prefixes`,
aborts a rebase on conflict, and pushes plainly. A rejected push is retried after the
next pull; history on the remote is never rewritten.
"""

import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from claudechestra.vault.kb import KB_DIR

DEFAULT_TIMEOUT_S = 60.0

GitRun = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
"""Runs `git <args>` in the vault and returns the finished process."""


def run_git(
    repo: Path, args: Sequence[str], *, timeout_s: float = DEFAULT_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    """Run git in `repo` with a timeout and without ever prompting for credentials.

    Raises `subprocess.TimeoutExpired` when the timeout is hit.
    """
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=os.environ | {"GIT_TERMINAL_PROMPT": "0"},
        check=False,
    )


@dataclass(frozen=True)
class SyncResult:
    ok: bool
    conflict: bool = False
    error: str | None = None


class SyncSafetyError(Exception):
    """A commit was asked for a path the agent may not touch."""


class GitError(Exception):
    """git failed in a way the caller did not expect."""


class VaultSync:
    def __init__(
        self,
        repo: Path,
        allowed_prefixes: tuple[str, ...] = ("Agent/",),
        author: tuple[str, str] = ("agent", "agent@claudechestra.local"),
        run: GitRun | None = None,
    ) -> None:
        if not allowed_prefixes or not all(p.endswith("/") for p in allowed_prefixes):
            raise ValueError("allowed_prefixes must be folder prefixes ending in '/'")
        self._repo = repo
        self._allowed = allowed_prefixes
        self._author = author
        self._run: GitRun = run or partial(run_git, repo)

    def pull(self) -> SyncResult:
        """`git pull --rebase --autostash`; on conflict abort the rebase and report it."""
        try:
            proc = self._run(["pull", "--rebase", "--autostash"])
        except subprocess.TimeoutExpired:
            self.abort_stale_rebase()
            return SyncResult(ok=False, error="timeout")
        if proc.returncode == 0:
            return SyncResult(ok=True)
        conflict = self.abort_stale_rebase()
        return SyncResult(ok=False, conflict=conflict, error=_tail(proc))

    def commit(self, paths: Sequence[str], message: str, *, kb_paths: Sequence[str] = ()) -> bool:
        """Commit exactly `paths` and `kb_paths` as the agent. False if none of them changed.

        `paths` must be under `allowed_prefixes`. `kb_paths` are KB notes skills wrote and
        must be `KB/<module id>/...md`; only through this argument may a KB path be committed.
        Paths that are neither on disk nor tracked have nothing to stage and are skipped
        (e.g. an owner's uncommitted inbox note the store moved); every path is still
        checked first, and one bad path refuses the whole commit.
        """
        for path in paths:
            self._check_path(path)
        for path in kb_paths:
            self._check_kb_path(path)
        paths = self._stageable([*paths, *kb_paths])
        if not paths:
            return False
        self._checked(["add", "-A", "--", *paths])
        if self._run(["diff", "--cached", "--quiet", "--", *paths]).returncode == 0:
            return False
        name, email = self._author
        identity = ["-c", f"user.name={name}", "-c", f"user.email={email}"]
        self._checked([*identity, "commit", "-q", "-m", message, "--", *paths])
        return True

    def is_committed(self, path: str) -> bool:
        """True when `path` is tracked and has no uncommitted changes, staged or not.

        Read-only, so any vault path is allowed; `..` and absolute paths are refused.
        """
        self._check_shape(path)
        if self._run(["ls-files", "--error-unmatch", "--", path]).returncode != 0:
            return False
        return self._checked(["status", "--porcelain", "--", path]).stdout == ""

    def head(self) -> str | None:
        """The current ``HEAD`` SHA; ``None`` when there is no commit yet or git timed out."""
        try:
            proc = self._run(["rev-parse", "--verify", "-q", "HEAD"])
        except subprocess.TimeoutExpired:
            return None
        return proc.stdout.strip() if proc.returncode == 0 else None

    def changed_paths(self, old: str, new: str) -> list[str]:
        """Vault-relative paths that differ between two commits, sorted. Raises ``GitError``."""
        proc = self._checked(["diff", "--name-only", "-z", old, new])  # -z: names unquoted
        return sorted(p for p in proc.stdout.split("\0") if p)

    def push(self) -> SyncResult:
        """Plain `git push`. If the remote moved, report it; the next cycle pulls first."""
        try:
            proc = self._run(["push"])
        except subprocess.TimeoutExpired:
            return SyncResult(ok=False, error="timeout")
        if proc.returncode == 0:
            return SyncResult(ok=True)
        return SyncResult(ok=False, error=_tail(proc))

    def abort_stale_rebase(self) -> bool:
        """Abort a rebase left in progress (e.g. by a crash). True if one was aborted."""
        if not self.rebase_in_progress():
            return False
        self._checked(["rebase", "--abort"])
        return True

    def rebase_in_progress(self) -> bool:
        proc = self._checked(
            ["rev-parse", "--git-path", "rebase-merge", "--git-path", "rebase-apply"]
        )
        return any((self._repo / p).exists() for p in proc.stdout.split())

    def _stageable(self, paths: Sequence[str]) -> list[str]:
        """Drop paths that are neither on disk nor tracked."""
        if not paths:
            return []
        tracked = set(self._checked(["ls-files", "-z", "--", *paths]).stdout.split("\0"))
        return [p for p in paths if p in tracked or os.path.lexists(self._repo / p)]

    def _check_path(self, path: str) -> None:
        self._check_shape(path)
        if not path.startswith(self._allowed):
            raise SyncSafetyError(f"agent may not commit {path!r}; allowed: {self._allowed}")

    def _check_kb_path(self, path: str) -> None:
        self._check_shape(path)
        parts = path.split("/")
        if parts[0] != KB_DIR or len(parts) < 3 or not path.endswith(".md"):
            raise SyncSafetyError(f"KB commit must be {KB_DIR}/<module id>/...md: {path!r}")

    @staticmethod
    def _check_shape(path: str) -> None:
        if path.startswith("/") or any(part in ("", ".", "..") for part in path.split("/")):
            raise SyncSafetyError(f"path must be vault-relative without '..': {path!r}")

    def _checked(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        proc = self._run(args)
        if proc.returncode != 0:
            raise GitError(f"git {args[0]} failed: {_tail(proc)}")
        return proc


def _tail(proc: subprocess.CompletedProcess[str], lines: int = 20) -> str:
    text = (proc.stderr or proc.stdout).strip()
    return "\n".join(text.splitlines()[-lines:])
