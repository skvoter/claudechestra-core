"""Task notes with uncommitted owner edits are held, on real git repos (mac, phone, remote).

The agent must never handle, move or commit a note the owner changed on the Mac but did not
commit: its commit would carry the owner's edit under the agent's name.
"""

from datetime import datetime
from pathlib import Path

from claudechestra.models import TaskStatus
from claudechestra.vault.note import set_fields
from tests.gitrepo import Vaults, git, owner_commit
from tests.test_poller import (
    DONE_NOTE,
    NOTE,
    World,
    agent_commits,
    make_world,
    phone_approve,
    phone_push,
    picked,
    status_of,
)
from tests.vault.notes import age

LEGACY = "Agent/Tasks/x.md"
"""A finished note pushed straight to Agent/Tasks (the pre-033 layout)."""


def planned_task(w: World) -> None:
    """A task note planned by the agent, committed and pushed."""
    phone_push(w, "Agent/Inbox/x.md", NOTE)
    w.cycle()
    assert status_of((w.mac / picked()).read_text()) == "planned"
    assert git(w.mac, "status", "--porcelain", "--", picked()) == ""


def approve_on_mac_without_commit(w: World) -> str:
    text = set_fields((w.mac / picked()).read_text(), status=TaskStatus.APPROVED)
    (w.mac / picked()).write_text(text)
    return text


def test_uncommitted_approval_on_mac_is_not_run_or_committed(
    vaults: Vaults, tmp_path: Path
) -> None:
    w = make_world(vaults, tmp_path)
    planned_task(w)
    commits_before = len(agent_commits(w.mac))
    approved = approve_on_mac_without_commit(w)

    w.cycle()

    assert w.runner.calls == []
    assert (w.mac / picked()).read_text() == approved
    assert git(w.mac, "status", "--porcelain", "--", picked()).startswith(" M")
    assert len(agent_commits(w.mac)) == commits_before
    assert w.store.held == [picked()]


def test_after_owner_commits_the_approval_it_runs(vaults: Vaults, tmp_path: Path) -> None:
    w = make_world(vaults, tmp_path)
    planned_task(w)
    approved = approve_on_mac_without_commit(w)
    w.cycle()

    owner_commit(w.mac, picked(), approved, "approve on the mac")
    w.cycle()

    assert len(w.runner.calls) == 1
    assert status_of((w.mac / picked()).read_text()) == "done"
    assert w.store.held == []


def test_phone_approval_is_handled_on_first_cycle(vaults: Vaults, tmp_path: Path) -> None:
    w = make_world(vaults, tmp_path)
    planned_task(w)
    phone_approve(w, picked())

    w.cycle()

    assert len(w.runner.calls) == 1
    assert w.store.held == []


def test_uncommitted_finished_note_is_not_archived(vaults: Vaults, tmp_path: Path) -> None:
    w = make_world(vaults, tmp_path)
    phone_push(w, LEGACY, DONE_NOTE)
    assert w.sync.pull().ok
    edited = DONE_NOTE + "\nOwner note, not committed yet.\n"
    (w.mac / LEGACY).write_text(edited)
    age(w.mac / LEGACY, days=8, now=datetime.now())

    w.cycle()

    assert (w.mac / LEGACY).read_text() == edited
    assert not list((w.mac / "Agent/Archive").rglob("x.md"))
