import inspect
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from claudechestra.vault import git as git_module
from claudechestra.vault.git import (
    GitError,
    SyncResult,
    SyncSafetyError,
    VaultSync,
    run_git,
)
from tests.gitrepo import Vaults, git, owner_commit, write

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD")


def rebase_in_progress(repo: Path) -> bool:
    return any(
        (repo / git(repo, "rev-parse", "--git-path", name)).exists()
        for name in ("rebase-merge", "rebase-apply")
    )


# --- runner -----------------------------------------------------------------


def test_run_git_disables_terminal_prompt(vaults: Vaults) -> None:
    proc = run_git(vaults.mac, ["-c", "alias.e=!env", "e"])
    assert proc.returncode == 0
    assert "GIT_TERMINAL_PROMPT=0" in proc.stdout.splitlines()


def test_run_git_times_out(vaults: Vaults) -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        run_git(vaults.mac, ["-c", "alias.s=!sleep 5", "s"], timeout_s=0.2)


# --- commit: safety ---------------------------------------------------------


def test_commit_under_agent_succeeds(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")

    assert VaultSync(vaults.mac).commit(["Agent/Tasks/x.md"], "agent: x") is True

    assert git(vaults.mac, "log", "-1", "--name-only", "--format=") == "Agent/Tasks/x.md"


@pytest.mark.parametrize(
    "path",
    [
        "KB/notes.md",
        "README.md",
        "Agent/../KB/notes.md",
        "Agent/Tasks/../../README.md",
        "/Agent/x.md",
        "Agentx/y.md",
        "Agent",
        "",
    ],
)
def test_commit_outside_agent_refused(vaults: Vaults, path: str) -> None:
    write(vaults.mac, "KB/notes.md", "changed by agent\n")
    before = head(vaults.mac)

    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).commit([path], "sneaky")

    assert head(vaults.mac) == before
    assert git(vaults.mac, "diff", "--cached", "--name-only") == ""


def test_commit_mixed_paths_refused_entirely(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")
    write(vaults.mac, "KB/notes.md", "changed\n")
    before = head(vaults.mac)

    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).commit(["Agent/Tasks/x.md", "KB/notes.md"], "mixed")

    assert head(vaults.mac) == before
    assert git(vaults.mac, "diff", "--cached", "--name-only") == ""


def test_kb_prefix_allowed_when_configured(vaults: Vaults) -> None:
    write(vaults.mac, "KB/notes.md", "seeded\n")
    sync = VaultSync(vaults.mac, allowed_prefixes=("Agent/", "KB/"))

    assert sync.commit(["KB/notes.md"], "seed KB") is True
    assert git(vaults.mac, "status", "--porcelain") == ""


def test_commit_kb_paths_commits_module_kb_note(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")
    write(vaults.mac, "KB/audio/a.md", "# Note\n")

    assert VaultSync(vaults.mac).commit(
        ["Agent/Tasks/x.md"], "agent: x", kb_paths=["KB/audio/a.md"]
    )

    files = git(vaults.mac, "log", "-1", "--name-only", "--format=").splitlines()
    assert sorted(files) == ["Agent/Tasks/x.md", "KB/audio/a.md"]
    assert git(vaults.mac, "log", "-1", "--format=%an") == "agent"


def test_commit_kb_paths_only_returns_true(vaults: Vaults) -> None:
    write(vaults.mac, "KB/audio/sub/a.md", "# Note\n")

    assert VaultSync(vaults.mac).commit([], "agent: kb", kb_paths=["KB/audio/sub/a.md"]) is True
    assert git(vaults.mac, "status", "--porcelain") == ""


def test_commit_kb_path_in_paths_refused(vaults: Vaults) -> None:
    write(vaults.mac, "KB/audio/a.md", "# Note\n")
    before = head(vaults.mac)

    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).commit(["KB/audio/a.md"], "sneaky")

    assert head(vaults.mac) == before


@pytest.mark.parametrize(
    "path",
    [
        "KB/notes.md",
        "KB/audio/x.txt",
        "KB/audio/",
        "Agent/Tasks/x.md",
        "KB/../README.md",
        "KB/audio/../../README.md",
        "/KB/audio/b.md",
        "KBx/audio/b.md",
        "",
    ],
)
def test_commit_bad_kb_paths_refused(vaults: Vaults, path: str) -> None:
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")
    write(vaults.mac, "KB/notes.md", "changed by agent\n")
    write(vaults.mac, "KB/audio/x.txt", "text\n")
    before = head(vaults.mac)

    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).commit(["Agent/Tasks/x.md"], "sneaky", kb_paths=[path])

    assert head(vaults.mac) == before
    assert git(vaults.mac, "diff", "--cached", "--name-only") == ""


def test_commit_author_is_agent(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")

    VaultSync(vaults.mac).commit(["Agent/Tasks/x.md"], "agent: x")

    assert git(vaults.mac, "log", "-1", "--format=%an <%ae>|%cn <%ce>") == (
        "agent <agent@claudechestra.local>|agent <agent@claudechestra.local>"
    )


def test_commit_does_not_sweep_in_other_changes(vaults: Vaults) -> None:
    write(vaults.mac, "README.md", "owner staged\n")
    git(vaults.mac, "add", "README.md")
    write(vaults.mac, "KB/notes.md", "owner unstaged\n")
    write(vaults.mac, "Agent/Tasks/x.md", "task\n")

    VaultSync(vaults.mac).commit(["Agent/Tasks/x.md"], "agent: x")

    assert git(vaults.mac, "log", "-1", "--name-only", "--format=") == "Agent/Tasks/x.md"
    status = git(vaults.mac, "status", "--porcelain").splitlines()
    assert "M  README.md" in status
    assert " M KB/notes.md" in status


def test_commit_deletion(vaults: Vaults) -> None:
    (vaults.mac / "Agent/Tasks/.gitkeep").unlink()

    assert VaultSync(vaults.mac).commit(["Agent/Tasks/.gitkeep"], "remove") is True

    assert git(vaults.mac, "ls-files", "Agent") == ""


def test_commit_move(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Inbox/x.md", "task\n")
    VaultSync(vaults.mac).commit(["Agent/Inbox/x.md"], "add")
    (vaults.mac / "Agent/Tasks/x.md").write_bytes((vaults.mac / "Agent/Inbox/x.md").read_bytes())
    (vaults.mac / "Agent/Inbox/x.md").unlink()

    VaultSync(vaults.mac).commit(["Agent/Inbox/x.md", "Agent/Tasks/x.md"], "move")

    assert git(vaults.mac, "ls-files", "Agent") == "Agent/Tasks/.gitkeep\nAgent/Tasks/x.md"
    assert git(vaults.mac, "status", "--porcelain") == ""


def test_commit_nothing_changed_returns_false(vaults: Vaults) -> None:
    before = head(vaults.mac)

    assert VaultSync(vaults.mac).commit(["Agent/Tasks/.gitkeep"], "noop") is False
    assert head(vaults.mac) == before


def test_commit_no_paths_returns_false(vaults: Vaults) -> None:
    assert VaultSync(vaults.mac).commit([], "noop") is False


@pytest.mark.parametrize("prefixes", [(), ("Agent",), ("Agent/", "")])
def test_allowed_prefixes_must_be_folders(vaults: Vaults, prefixes: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="allowed_prefixes"):
        VaultSync(vaults.mac, allowed_prefixes=prefixes)


def test_commit_only_gone_untracked_paths_returns_false(vaults: Vaults) -> None:
    before = head(vaults.mac)

    assert VaultSync(vaults.mac).commit(["Agent/Tasks/missing.md"], "nope") is False
    assert head(vaults.mac) == before


def test_commit_git_failure_raises_git_error(tmp_path: Path) -> None:
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()

    with pytest.raises(GitError):
        VaultSync(not_a_repo).commit(["Agent/Tasks/x.md"], "nope")


def test_commit_skips_untracked_moved_inbox_note(vaults: Vaults) -> None:
    """The owner's uncommitted inbox note was moved on disk: only the new path is staged."""
    write(vaults.mac, "Agent/Inbox/a.md", "task\n")
    (vaults.mac / "Agent/Tasks").mkdir(parents=True, exist_ok=True)
    (vaults.mac / "Agent/Inbox/a.md").rename(vaults.mac / "Agent/Tasks/a.md")

    sync = VaultSync(vaults.mac)
    assert sync.commit(["Agent/Inbox/a.md", "Agent/Tasks/a.md"], "pick up") is True

    assert git(vaults.mac, "log", "-1", "--name-only", "--format=") == "Agent/Tasks/a.md"


def test_commit_tracked_deletion_kept_beside_gone_untracked_path(vaults: Vaults) -> None:
    (vaults.mac / "Agent/Tasks/.gitkeep").unlink()

    sync = VaultSync(vaults.mac)
    assert sync.commit(["Agent/Inbox/gone.md", "Agent/Tasks/.gitkeep"], "remove") is True

    assert git(vaults.mac, "log", "-1", "--name-only", "--format=") == "Agent/Tasks/.gitkeep"
    assert git(vaults.mac, "ls-files", "Agent") == ""


def test_commit_gone_untracked_outside_prefix_still_refused(vaults: Vaults) -> None:
    before = head(vaults.mac)

    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).commit(["Agent/x.md", "Other/gone.md"], "nope")
    assert head(vaults.mac) == before


# --- is_committed -----------------------------------------------------------


def test_is_committed_false_for_untracked(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Inbox/a.md", "task\n")

    assert VaultSync(vaults.mac).is_committed("Agent/Inbox/a.md") is False


def test_is_committed_false_for_unstaged_edit(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/.gitkeep", "edited\n")

    assert VaultSync(vaults.mac).is_committed("Agent/Tasks/.gitkeep") is False


def test_is_committed_false_for_staged_edit(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Tasks/.gitkeep", "edited\n")
    git(vaults.mac, "add", "--", "Agent/Tasks/.gitkeep")

    assert VaultSync(vaults.mac).is_committed("Agent/Tasks/.gitkeep") is False


def test_is_committed_false_for_staged_new_file(vaults: Vaults) -> None:
    write(vaults.mac, "Agent/Inbox/a.md", "task\n")
    git(vaults.mac, "add", "--", "Agent/Inbox/a.md")

    assert VaultSync(vaults.mac).is_committed("Agent/Inbox/a.md") is False


def test_is_committed_false_for_missing_path(vaults: Vaults) -> None:
    assert VaultSync(vaults.mac).is_committed("Agent/Inbox/missing.md") is False


def test_is_committed_true_for_clean_tracked(vaults: Vaults) -> None:
    owner_commit(vaults.mac, "Agent/Inbox/a.md", "task\n")

    assert VaultSync(vaults.mac).is_committed("Agent/Inbox/a.md") is True


def test_is_committed_allows_paths_outside_prefixes(vaults: Vaults) -> None:
    assert VaultSync(vaults.mac).is_committed("README.md") is True


@pytest.mark.parametrize("path", ["../x", "/etc/passwd", "Agent/../README.md", "Agent//x.md"])
def test_is_committed_refuses_bad_paths(vaults: Vaults, path: str) -> None:
    with pytest.raises(SyncSafetyError):
        VaultSync(vaults.mac).is_committed(path)


# --- pull / push ------------------------------------------------------------


def test_pull_brings_in_phone_note(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Inbox/new.md", "from phone\n")
    git(vaults.phone, "push", "-q")

    assert VaultSync(vaults.mac).pull() == SyncResult(ok=True)

    assert (vaults.mac / "Agent/Inbox/new.md").read_text() == "from phone\n"


def test_pull_with_dirty_owner_file_succeeds(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Inbox/new.md", "from phone\n")
    git(vaults.phone, "push", "-q")
    write(vaults.mac, "KB/notes.md", "owner typing in Obsidian\n")

    assert VaultSync(vaults.mac).pull().ok

    assert (vaults.mac / "Agent/Inbox/new.md").exists()
    assert (vaults.mac / "KB/notes.md").read_text() == "owner typing in Obsidian\n"


def test_pull_conflict_aborts(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Tasks/t.md", "status: approved\n")
    git(vaults.phone, "push", "-q")
    sync = VaultSync(vaults.mac)
    write(vaults.mac, "Agent/Tasks/t.md", "status: planned\n")
    sync.commit(["Agent/Tasks/t.md"], "agent: plan")
    local = head(vaults.mac)

    result = sync.pull()

    assert not result.ok
    assert result.conflict
    assert result.error
    assert not rebase_in_progress(vaults.mac)
    assert head(vaults.mac) == local
    assert (vaults.mac / "Agent/Tasks/t.md").read_text() == "status: planned\n"


def test_push_rejected_then_recovers(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Inbox/a.md", "phone\n")
    git(vaults.phone, "push", "-q")
    sync = VaultSync(vaults.mac)
    write(vaults.mac, "Agent/Tasks/b.md", "mac\n")
    sync.commit(["Agent/Tasks/b.md"], "agent: b")

    rejected = sync.push()
    assert not rejected.ok
    assert not rejected.conflict

    assert sync.pull().ok
    assert sync.push().ok
    remote_files = git(vaults.remote, "ls-tree", "-r", "--name-only", "main")
    assert "Agent/Inbox/a.md" in remote_files
    assert "Agent/Tasks/b.md" in remote_files


def test_push_failure_without_remote(vaults: Vaults) -> None:
    git(vaults.mac, "remote", "remove", "origin")

    result = VaultSync(vaults.mac).push()

    assert not result.ok
    assert result.error


def test_pull_failure_without_remote(vaults: Vaults) -> None:
    git(vaults.mac, "remote", "remove", "origin")

    result = VaultSync(vaults.mac).pull()

    assert not result.ok
    assert not result.conflict
    assert result.error


class TimingOutGit:
    """Runner that times out on network commands and delegates the rest to git."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo

    def __call__(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if args[0] in ("pull", "push"):
            raise subprocess.TimeoutExpired(["git", *args], 60)
        return run_git(self.repo, args)


@pytest.mark.parametrize("op", ["pull", "push"])
def test_timeout_returns_not_ok(vaults: Vaults, op: str) -> None:
    sync = VaultSync(vaults.mac, run=TimingOutGit(vaults.mac))

    result = sync.pull() if op == "pull" else sync.push()

    assert result == SyncResult(ok=False, error="timeout")


# --- recovery ---------------------------------------------------------------


def test_abort_stale_rebase(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Tasks/t.md", "phone\n")
    git(vaults.phone, "push", "-q")
    owner_commit(vaults.mac, "Agent/Tasks/t.md", "mac\n")
    # A crash mid-sync leaves the rebase in progress.
    git(vaults.mac, "pull", "--rebase", "-q", check=False)
    assert rebase_in_progress(vaults.mac)
    sync = VaultSync(vaults.mac)

    assert sync.abort_stale_rebase() is True
    assert not rebase_in_progress(vaults.mac)
    assert sync.abort_stale_rebase() is False


def test_rebase_in_progress_is_public(vaults: Vaults) -> None:
    sync = VaultSync(vaults.mac)
    assert sync.rebase_in_progress() is False
    owner_commit(vaults.phone, "Agent/Tasks/t.md", "phone\n")
    git(vaults.phone, "push", "-q")
    owner_commit(vaults.mac, "Agent/Tasks/t.md", "mac\n")
    git(vaults.mac, "pull", "--rebase", "-q", check=False)

    assert sync.rebase_in_progress() is True


# --- never force-push -------------------------------------------------------


def test_module_never_force_pushes() -> None:
    source = inspect.getsource(git_module)

    assert "force" not in source.lower()
    assert '"+' not in source


# --- head and changed paths (for cycle logging) -----------------------------


def test_head_is_none_in_an_empty_repo(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q", "-b", "main")

    assert VaultSync(tmp_path).head() is None


def test_head_is_the_current_sha(vaults: Vaults) -> None:
    assert VaultSync(vaults.mac).head() == head(vaults.mac)


def test_changed_paths_lists_files_between_two_commits_sorted(vaults: Vaults) -> None:
    old = head(vaults.mac)
    write(vaults.mac, "Notes/b.md", "b\n")
    write(vaults.mac, "Agent/Tasks/a.md", "a\n")
    git(vaults.mac, "add", "-A")
    git(vaults.mac, "commit", "-q", "-m", "two files")

    assert VaultSync(vaults.mac).changed_paths(old, head(vaults.mac)) == [
        "Agent/Tasks/a.md",
        "Notes/b.md",
    ]


def test_changed_paths_raises_git_error_for_an_unknown_commit(vaults: Vaults) -> None:
    with pytest.raises(GitError):
        VaultSync(vaults.mac).changed_paths("0" * 40, head(vaults.mac))


def test_changed_paths_keeps_non_ascii_names_readable(vaults: Vaults) -> None:
    old = head(vaults.mac)
    owner_commit(vaults.mac, "Notes/заметка.md", "x\n")

    assert VaultSync(vaults.mac).changed_paths(old, head(vaults.mac)) == ["Notes/заметка.md"]


def test_head_is_none_when_git_times_out(vaults: Vaults) -> None:
    def slow(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(["git", *args], 1)

    assert VaultSync(vaults.mac, run=slow).head() is None
