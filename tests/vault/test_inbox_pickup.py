"""Inbox pickup end to end: MarkdownTaskStore with VaultSync.is_committed on real git clones."""

import shutil
from datetime import datetime

import pytest

from claudechestra.vault.git import VaultSync
from claudechestra.vault.store import MarkdownTaskStore
from tests.gitrepo import Vaults, git, owner_commit, write

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

NOTE = (
    "---\nstatus: new\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n"
    "# A task\n\nDo something.\n"
)


def make_store(sync: VaultSync, vaults: Vaults) -> MarkdownTaskStore:
    return MarkdownTaskStore(
        vaults.mac, clock=lambda: datetime(2026, 12, 20), is_committed=sync.is_committed
    )


def last_author(vaults: Vaults) -> str:
    return git(vaults.mac, "log", "-1", "--format=%an")


def test_uncommitted_mac_note_waits_then_is_picked_up(vaults: Vaults) -> None:
    sync = VaultSync(vaults.mac)
    store = make_store(sync, vaults)
    write(vaults.mac, "Agent/Inbox/a.md", NOTE)

    assert store.poll() == []
    assert (vaults.mac / "Agent/Inbox/a.md").exists()
    assert store.touched_paths() == []

    owner_commit(vaults.mac, "Agent/Inbox/a.md", NOTE)
    tasks = store.poll()

    assert [t.id for t in tasks] == ["Agent/Tasks/a.md"]
    assert sync.commit(store.touched_paths(), "pick up") is True
    assert last_author(vaults) == "agent"
    assert git(vaults.mac, "status", "--porcelain", "--", "Agent") == ""


def test_phone_note_picked_up_on_first_poll(vaults: Vaults) -> None:
    owner_commit(vaults.phone, "Agent/Inbox/p.md", NOTE)
    git(vaults.phone, "push", "-q")
    sync = VaultSync(vaults.mac)
    assert sync.pull().ok
    store = make_store(sync, vaults)

    tasks = store.poll()

    assert [t.id for t in tasks] == ["Agent/Tasks/p.md"]
    assert sync.commit(store.touched_paths(), "pick up") is True
    assert last_author(vaults) == "agent"
    assert git(vaults.mac, "ls-files", "Agent/Inbox") == ""
