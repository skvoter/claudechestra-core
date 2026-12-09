"""The read-only task reader that monitoring uses: lists and reads notes, never changes them."""

import os
from pathlib import Path

import pytest

from claudechestra.models import TaskStatus
from claudechestra.vault import note
from claudechestra.vault.store import (
    ARCHIVE,
    INBOX,
    TASKS,
    MarkdownTaskReader,
    TaskIdError,
    checked_note_path,
)
from tests.vault.notes import note_text, put

PLAN = "<!-- plan:start -->\nrun_id: r1\n<!-- plan:end -->"


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    path = tmp_path / "vault"
    path.mkdir()
    return path


@pytest.fixture
def reader(vault: Path) -> MarkdownTaskReader:
    return MarkdownTaskReader(vault)


def mtime(path: Path, ts: float) -> None:
    os.utime(path, (ts, ts))


def seed(vault: Path) -> None:
    """One note in each folder, oldest in the inbox, newest in the archive."""
    mtime(put(vault, "Agent/Inbox/idea.md", note_text("new", "Idea")), 1_000)
    mtime(put(vault, "Agent/Tasks/beat.md", note_text("planned", "Beat")), 2_000)
    mtime(put(vault, "Agent/Archive/old.md", note_text("done", "Old")), 3_000)


# --- checked_note_path ---------------------------------------------------------------------


@pytest.mark.parametrize("task_id", ["Agent/Inbox/a.md", "Agent/Tasks/a.md", "Agent/Archive/a.md"])
def test_checked_note_path_accepts_the_allowed_folders(vault: Path, task_id: str) -> None:
    assert checked_note_path(vault, task_id, (INBOX, TASKS, ARCHIVE)) == vault / task_id


def test_checked_note_path_refuses_a_folder_not_allowed(vault: Path) -> None:
    with pytest.raises(TaskIdError, match=TASKS):
        checked_note_path(vault, "Agent/Archive/a.md", (TASKS,))


# --- list ----------------------------------------------------------------------------------


def test_lists_all_three_folders_with_folder_field(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    entries = reader.list_tasks()

    assert [(e.task.id, e.folder) for e in entries] == [
        ("Agent/Archive/old.md", "archive"),
        ("Agent/Tasks/beat.md", "tasks"),
        ("Agent/Inbox/idea.md", "inbox"),
    ]
    assert entries[0].task.title == "Old"
    assert entries[0].updated.timestamp() == 3_000
    assert entries[0].updated.tzinfo is not None


def test_filters_by_one_status(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    assert [e.task.id for e in reader.list_tasks([TaskStatus.PLANNED])] == ["Agent/Tasks/beat.md"]


def test_filters_by_several_statuses(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    entries = reader.list_tasks([TaskStatus.NEW, TaskStatus.DONE])

    assert [e.task.id for e in entries] == ["Agent/Archive/old.md", "Agent/Inbox/idea.md"]


def test_folders_argument_limits_the_listing(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    entries = reader.list_tasks(folders=["inbox", "tasks"])

    assert [e.folder for e in entries] == ["tasks", "inbox"]


def test_ties_in_update_time_are_ordered_by_id(vault: Path, reader: MarkdownTaskReader) -> None:
    for name in ("b", "a", "c"):
        mtime(put(vault, f"Agent/Tasks/{name}.md", note_text("new")), 5_000)

    assert [e.task.id for e in reader.list_tasks()] == [
        "Agent/Tasks/a.md",
        "Agent/Tasks/b.md",
        "Agent/Tasks/c.md",
    ]


def test_broken_note_is_skipped_and_reported(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)
    put(vault, "Agent/Tasks/broken.md", "no frontmatter here\n")

    entries = reader.list_tasks()

    assert "Agent/Tasks/broken.md" not in [e.task.id for e in entries]
    assert len(entries) == 3
    assert [s.path for s in reader.skipped] == ["Agent/Tasks/broken.md"]


def test_skipped_is_reset_by_the_next_list(vault: Path, reader: MarkdownTaskReader) -> None:
    broken = put(vault, "Agent/Tasks/broken.md", "no frontmatter here\n")
    reader.list_tasks()
    broken.unlink()

    reader.list_tasks()

    assert reader.skipped == []


def test_missing_folders_are_fine(reader: MarkdownTaskReader) -> None:
    assert reader.list_tasks() == []


# --- read / read_section -------------------------------------------------------------------


def test_read_archived_note(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    entry = reader.read("Agent/Archive/old.md")

    assert entry.folder == "archive"
    assert entry.task.status is TaskStatus.DONE


def test_read_inbox_note(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)

    assert reader.read("Agent/Inbox/idea.md").folder == "inbox"


def test_read_section_of_archived_plan(vault: Path, reader: MarkdownTaskReader) -> None:
    text = note.replace_section(note_text("done"), "Plan", PLAN)
    put(vault, "Agent/Archive/old.md", text)

    plan = reader.read_section("Agent/Archive/old.md", "Plan")
    assert plan == note.read_section(text, "Plan")
    assert plan is not None
    assert PLAN in plan
    assert reader.read_section("Agent/Archive/old.md", "Result") == note.read_section(
        text, "Result"
    )


def test_read_missing_note_raises_file_not_found(reader: MarkdownTaskReader) -> None:
    with pytest.raises(FileNotFoundError):
        reader.read("Agent/Tasks/nope.md")


def test_read_broken_note_raises_note_format_error(vault: Path, reader: MarkdownTaskReader) -> None:
    put(vault, "Agent/Tasks/broken.md", "no frontmatter here\n")

    with pytest.raises(note.NoteFormatError):
        reader.read("Agent/Tasks/broken.md")


@pytest.mark.parametrize(
    "task_id",
    [
        "Agent/Tasks/../x.md",
        "Agent/Tasks/../../outside.md",
        "/etc/passwd",
        "Agent/Other/x.md",
        "Agent/Logs/run.md",
        "Agent/Tasks/sub/x.md",
        "Agent/Tasks/.hidden.md",
        "Agent/Tasks/x.txt",
        "Agent\\Tasks\\x.md",
        "Agent/Tasks/..",
        "",
        "Agent/Tasks/2026-12-20/sub/x.md",
        "Agent/Tasks/notadate/x.md",
        "Agent/Archive/2026-12-20/../../x.md",
    ],
)
def test_bad_ids_are_refused(vault: Path, reader: MarkdownTaskReader, task_id: str) -> None:
    with pytest.raises(TaskIdError):
        reader.read(task_id)
    with pytest.raises(TaskIdError):
        reader.read_section(task_id, "Plan")


def test_symlink_escape_is_refused(tmp_path: Path, vault: Path, reader: MarkdownTaskReader) -> None:
    secret = put(tmp_path, "secret.md", note_text("new", "Secret"))
    (vault / "Agent/Tasks").mkdir(parents=True)
    (vault / "Agent/Tasks/evil.md").symlink_to(secret)

    with pytest.raises(TaskIdError):
        reader.read("Agent/Tasks/evil.md")


# --- read-only ---------------------------------------------------------------------------


def snapshot(vault: Path) -> dict[str, tuple[bytes, int]]:
    return {
        str(p.relative_to(vault)): (p.read_bytes(), p.stat().st_mtime_ns)
        for p in sorted(vault.rglob("*"))
        if p.is_file()
    }


def test_reader_changes_nothing(vault: Path, reader: MarkdownTaskReader) -> None:
    seed(vault)
    put(vault, "Agent/Tasks/broken.md", "no frontmatter here\n")
    before = snapshot(vault)

    for entry in reader.list_tasks():
        reader.read(entry.task.id)
        reader.read_section(entry.task.id, "Plan")
        reader.read_section(entry.task.id, "Result")

    assert snapshot(vault) == before
    assert (vault / "Agent/Inbox/idea.md").exists()


def test_reader_has_no_write_methods() -> None:
    for name in ("update", "append_section", "poll", "archive", "touched_paths", "reset_touched"):
        assert not hasattr(MarkdownTaskReader, name), name


def test_lists_and_reads_dated_notes(vault: Path, reader: MarkdownTaskReader) -> None:
    mtime(put(vault, "Agent/Tasks/2026-12-20/0002-t.md", note_text("planned", "T")), 2_000)
    mtime(put(vault, "Agent/Archive/2026-12-01/0001-a.md", note_text("done", "A")), 1_000)

    entries = reader.list_tasks()

    assert [(e.task.id, e.folder) for e in entries] == [
        ("Agent/Tasks/2026-12-20/0002-t.md", "tasks"),
        ("Agent/Archive/2026-12-01/0001-a.md", "archive"),
    ]
    assert reader.read("Agent/Archive/2026-12-01/0001-a.md").task.title == "A"
