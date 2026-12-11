"""Phase 1 "done when": a task note goes new -> planned -> approved -> running -> done end to end.

Real composition root, real git (bare remote, "mac" vault where the agent runs, "phone" where the
owner edits), real runner child process and command helper; only the planner is a fake. Every
test also checks the agent's commits (scenario 6): they touch only ``Agent/`` and the ``KB/<id>/``
folder of a module that ran, are authored ``agent``, and are never force-pushed.
"""

from collections.abc import Collection
from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from claudechestra.models import TaskStatus
from claudechestra.orchestrator import MISMATCH_MESSAGE
from claudechestra.poller import STOP_FILE
from claudechestra.vault.note import parse_note, set_fields
from tests.e2e.conftest import Driver, Lifecycle
from tests.gitrepo import git, needs_git, phone_push, phone_read, phone_remove

pytestmark = needs_git

INBOX = "Agent/Inbox/t.md"
PARSE_ID = "Agent/Tasks/t.md"
"""Any task id will do for reading a status from note text."""


def note(title: str) -> str:
    return (
        "---\nstatus: new\ncreated: 2026-12-05T21:10\nrun_id:\nplan_sha:\n---\n"
        f"# {title}\n\n{title} please.\n"
    )


def status(text: str) -> TaskStatus:
    return parse_note(PARSE_ID, text).status


def run_id_of(text: str) -> str:
    run_id = parse_note(PARSE_ID, text).run_id
    assert run_id is not None
    return run_id


def plan_task(e2e: Lifecycle, title: str = "Echo") -> str:
    """Owner adds a task on the phone; one cycle plans it. Returns the planned note text."""
    phone_push(e2e.vaults, INBOX, note(title), "new task")
    e2e.cycle()
    planned = phone_read(e2e.vaults, e2e.task)
    assert status(planned) == TaskStatus.PLANNED
    return planned


def phone_set(e2e: Lifecycle, text: str, new: TaskStatus) -> None:
    phone_push(e2e.vaults, e2e.task, set_fields(text, status=new), f"owner: {new.value}")


# --- scenario 6 checks ------------------------------------------------------------------------


def agent_paths(remote: Path, kb_modules: Collection[str]) -> set[str]:
    """Check every commit on the remote; return the paths the agent's commits touched."""
    allowed = ("Agent/", *(f"KB/{m}/" for m in sorted(kb_modules)))
    touched: set[str] = set()
    for sha in git(remote, "rev-list", "main").splitlines():
        author = git(remote, "log", "-1", "--format=%an <%ae>", sha)
        if author != "agent <agent@claudechestra.local>":
            assert author == "owner <owner@example.com>", f"{sha}: unexpected author {author}"
            continue
        paths = git(remote, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha)
        for path in paths.splitlines():
            assert path.startswith(allowed), f"agent commit {sha} touched {path}"
            touched.add(path)
    return touched


def assert_no_force_push(remote: Path) -> None:
    """Each update of ``main`` on the remote descends from the one before."""
    shas = git(remote, "reflog", "show", "--format=%H", "refs/heads/main").splitlines()
    assert len(shas) >= 2, "remote reflog is empty: the check would prove nothing"
    for newer, older in pairwise(shas):
        git(remote, "merge-base", "--is-ancestor", older, newer)


def assert_agent_commits_clean(e2e: Lifecycle, kb_modules: Collection[str] = ()) -> set[str]:
    touched = agent_paths(e2e.vaults.remote, kb_modules)
    assert touched, "the agent committed nothing"
    assert_no_force_push(e2e.vaults.remote)
    return touched


def statuses_on_remote(remote: Path, task: str) -> list[str]:
    """The task's status in each remote commit (inbox or tasks path), consecutive repeats merged."""
    seen: list[str] = []
    for sha in git(remote, "rev-list", "--reverse", "main").splitlines():
        for rel in (INBOX, task):
            text = git(remote, "show", f"{sha}:{rel}", check=False)
            if text:
                value = status(text + "\n").value
                if not seen or seen[-1] != value:
                    seen.append(value)
    return seen


# --- 1. happy path ----------------------------------------------------------------------------


@pytest.mark.parametrize("driver", ["daemon", "cli"])
def test_happy_path(e2e: Lifecycle, driver: Driver) -> None:
    vaults = e2e.vaults
    phone_push(vaults, INBOX, note("Echo"), "new task")

    e2e.cycle(driver)

    planned = phone_read(vaults, e2e.task)
    assert not (vaults.phone / INBOX).exists()
    task = parse_note(e2e.task, planned)
    assert task.status == TaskStatus.PLANNED
    assert task.plan_sha
    assert task.run_id
    assert "## Plan" in planned
    assert "fake.echo" in planned
    assert "ops.say" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle(driver)

    done = phone_read(vaults, e2e.task)
    assert status(done) == TaskStatus.DONE
    run_id = run_id_of(done)
    output = e2e.output_root / run_id / "echo.txt"
    assert output.read_text() == "hello"
    result = done.split("## Result", 1)[1]
    assert str(output) in result
    log_text = (vaults.phone / f"Agent/Logs/{run_id}.md").read_text()
    assert "$ echo hello" in log_text
    assert "exit 0" in log_text
    assert (vaults.phone / "KB/fake/echo.md").read_text() == "hello\n"
    assert statuses_on_remote(vaults.remote, e2e.task) == [
        "new",
        "planned",
        "approved",
        "running",
        "done",
    ]

    touched = assert_agent_commits_clean(e2e, {"fake"})
    assert "KB/fake/echo.md" in touched
    assert f"Agent/Logs/{run_id}.md" in touched


# --- 2. edited plan ---------------------------------------------------------------------------


def test_edited_plan_is_not_run(e2e: Lifecycle) -> None:
    planned = plan_task(e2e)
    run_id = run_id_of(planned)
    edited = planned.replace("Echo hello.", "Echo bye.", 1)
    assert edited != planned

    phone_set(e2e, edited, TaskStatus.APPROVED)
    e2e.cycle()

    text = phone_read(e2e.vaults, e2e.task)
    assert status(text) == TaskStatus.PLANNED
    assert MISMATCH_MESSAGE in text
    assert not (e2e.output_root / run_id).exists()
    assert not (e2e.vaults.phone / f"Agent/Logs/{run_id}.md").exists()
    assert len(e2e.planner.calls) == 1
    assert_agent_commits_clean(e2e)


# --- 3. rejected ------------------------------------------------------------------------------


def test_rejected_is_not_run_and_archived_after_8_days(e2e: Lifecycle) -> None:
    planned = plan_task(e2e)
    run_id = run_id_of(planned)

    phone_set(e2e, planned, TaskStatus.REJECTED)
    report = e2e.cycle()

    assert report is not None
    assert report.archived == ()
    assert status(phone_read(e2e.vaults, e2e.task)) == TaskStatus.REJECTED
    assert not (e2e.output_root / run_id).exists()
    assert not (e2e.vaults.phone / f"Agent/Logs/{run_id}.md").exists()

    e2e.clock.advance(timedelta(days=8))
    report = e2e.cycle()

    assert report is not None
    assert report.archived
    assert status(phone_read(e2e.vaults, e2e.archived)) == TaskStatus.REJECTED
    assert not (e2e.vaults.phone / e2e.task).exists()
    assert_agent_commits_clean(e2e)


# --- 4. kill switch ---------------------------------------------------------------------------


def test_kill_switch_pauses_and_resumes(e2e: Lifecycle) -> None:
    vaults = e2e.vaults
    phone_push(vaults, STOP_FILE, "stop\n", "owner: stop")
    phone_push(vaults, INBOX, note("Echo"), "new task")
    head = git(vaults.remote, "rev-parse", "main")

    report = e2e.cycle()

    assert report is not None
    assert report.paused
    assert e2e.planner.calls == []
    assert git(vaults.remote, "rev-parse", "main") == head
    assert (vaults.mac / INBOX).exists()

    phone_remove(vaults, STOP_FILE, "owner: resume")
    report = e2e.cycle()

    assert report is not None
    assert not report.paused
    assert status(phone_read(vaults, e2e.task)) == TaskStatus.PLANNED
    assert not (vaults.phone / INBOX).exists()
    assert_agent_commits_clean(e2e)


# --- 5. destructive skill ---------------------------------------------------------------------


def test_destructive_skill_fails_preflight(e2e: Lifecycle) -> None:
    kb_before = git(e2e.vaults.remote, "rev-parse", "main:KB")
    planned = plan_task(e2e, "Wipe")
    run_id = run_id_of(planned)
    assert "ops.wipe" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle()

    text = phone_read(e2e.vaults, e2e.task)
    assert status(text) == TaskStatus.FAILED
    assert "destructive steps are refused" in text
    assert not (e2e.output_root / run_id).exists()
    assert git(e2e.vaults.remote, "rev-parse", "main:KB") == kb_before
    log_text = (e2e.vaults.phone / f"Agent/Logs/{run_id}.md").read_text()
    assert "destructive steps are refused" in log_text
    assert_agent_commits_clean(e2e)


# --- 7. built-in notes module -----------------------------------------------------------------


def test_write_note_is_committed_to_kb(e2e: Lifecycle) -> None:
    planned = plan_task(e2e, "Note")
    assert "notes.write_note" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle()

    done = phone_read(e2e.vaults, e2e.task)
    assert status(done) == TaskStatus.DONE
    assert "KB/notes/Live check.md" in done.split("## Result", 1)[1]
    note_text = (e2e.vaults.phone / "KB/notes/Live check.md").read_text()
    assert note_text == "Hello from the agent.\n"
    touched = assert_agent_commits_clean(e2e, {"notes"})
    assert "KB/notes/Live check.md" in touched


def test_write_note_in_folder_is_committed(e2e: Lifecycle) -> None:
    planned = plan_task(e2e, "Folder note")
    assert "notes.write_note" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle()

    done = phone_read(e2e.vaults, e2e.task)
    assert status(done) == TaskStatus.DONE
    note = "KB/notes/music projects/Folder check.md"
    assert (e2e.vaults.phone / note).read_text() == "In a folder.\n"
    touched = assert_agent_commits_clean(e2e, {"notes"})
    assert {p for p in touched if p.startswith("KB/")} == {note}


def test_edit_note_changes_only_that_note(e2e: Lifecycle) -> None:
    phone_push(e2e.vaults, "KB/notes/Shopping.md", "# Shopping\n\n- milk\n", "owner note")
    planned = plan_task(e2e, "Edit")
    assert "notes.edit_note" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle()

    done = phone_read(e2e.vaults, e2e.task)
    assert status(done) == TaskStatus.DONE
    note_text = (e2e.vaults.phone / "KB/notes/Shopping.md").read_text()
    assert note_text == "---\ntags:\n  - shopping\n---\n# Shopping\n\n- oat milk\n"
    touched = assert_agent_commits_clean(e2e, {"notes"})
    assert {p for p in touched if p.startswith("KB/")} == {"KB/notes/Shopping.md"}


def test_rename_tag_changes_only_the_listed_notes(e2e: Lifecycle) -> None:
    phone_push(e2e.vaults, "KB/notes/A.md", "---\ntags: [ideas]\n---\n# A\n", "owner note A")
    phone_push(e2e.vaults, "KB/notes/B.md", "---\ntags: [ideas, todo]\n---\n# B\n", "owner note B")
    phone_push(e2e.vaults, "KB/notes/C.md", "---\ntags: [ideas]\n---\n# C\n", "owner note C")
    planned = plan_task(e2e, "Retag")
    assert "notes.rename_tag" in planned

    phone_set(e2e, planned, TaskStatus.APPROVED)
    e2e.cycle()

    done = phone_read(e2e.vaults, e2e.task)
    assert status(done) == TaskStatus.DONE
    phone = e2e.vaults.phone
    assert (phone / "KB/notes/A.md").read_text() == "---\ntags: [idea]\n---\n# A\n"
    assert (phone / "KB/notes/B.md").read_text() == "---\ntags: [idea, todo]\n---\n# B\n"
    assert (phone / "KB/notes/C.md").read_text() == "---\ntags: [ideas]\n---\n# C\n"
    touched = assert_agent_commits_clean(e2e, {"notes"})
    assert {p for p in touched if p.startswith("KB/")} == {"KB/notes/A.md", "KB/notes/B.md"}
