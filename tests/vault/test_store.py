import logging
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import pytest

from claudechestra.interfaces import TaskSource, TaskStore
from claudechestra.models import TaskStatus
from claudechestra.vault import note
from claudechestra.vault.store import MarkdownTaskStore, TaskIdError
from tests.fakes import FakeNamer
from tests.vault.notes import NOW, age, note_text, put, read

FIXTURES = Path(__file__).parent / "fixtures"
DAY = "Agent/Tasks/2026-12-20"
"""Pickup day folder for ``NOW``."""
PICKED = f"{DAY}/0001-20261205-2110-slug.md"
"""Where the first ``note_text("new")`` picked up at ``NOW`` lands (``FakeNamer`` slug)."""
PLAIN = f"{DAY}/0001-20261220-1200-slug.md"
"""Where the first plain note picked up at ``NOW`` lands."""


def fixture(name: str) -> str:
    with (FIXTURES / name).open(encoding="utf-8", newline="") as f:
        return f.read()


def always_committed(_path: str) -> bool:
    return True


def leftovers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith("."))


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    return tmp_path / "vault"


@pytest.fixture
def namer() -> FakeNamer:
    return FakeNamer("slug")


@pytest.fixture
def store(vault: Path, namer: FakeNamer) -> MarkdownTaskStore:
    vault.mkdir()
    return MarkdownTaskStore(vault, clock=lambda: NOW, is_committed=always_committed, namer=namer)


# --- poll: inbox pickup --------------------------------------------------------------------


def test_inbox_new_note_is_moved_and_returned(vault: Path, store: MarkdownTaskStore) -> None:
    text = note_text("new")
    put(vault, "Agent/Inbox/x.md", text)

    tasks = store.poll()

    assert not (vault / "Agent/Inbox/x.md").exists()
    assert read(vault / PICKED) == text
    assert [t.id for t in tasks] == [PICKED]
    assert tasks[0].status is TaskStatus.NEW


def test_inbox_note_with_other_status_is_left_alone(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Inbox/x.md", note_text("planned"))

    assert store.poll() == []
    assert (vault / "Agent/Inbox/x.md").exists()
    assert store.touched_paths() == []


def test_repeated_inbox_name_gets_new_numbers_and_overwrites_nothing(
    vault: Path, store: MarkdownTaskStore
) -> None:
    original = note_text("done", "Original")
    put(vault, "Agent/Tasks/x.md", original)
    put(vault, "Agent/Inbox/x.md", note_text("new", "Second"))
    store.poll()
    put(vault, "Agent/Inbox/x.md", note_text("new", "Third"))
    store.poll()

    assert read(vault / "Agent/Tasks/x.md") == original
    assert store.get(PICKED).title == "Second"
    assert store.get(f"{DAY}/0002-20261205-2110-slug.md").title == "Third"


def test_inbox_subfolders_dotfiles_and_non_md_ignored(
    vault: Path, store: MarkdownTaskStore
) -> None:
    put(vault, "Agent/Inbox/sub/x.md", note_text("new"))
    put(vault, "Agent/Inbox/x.txt", note_text("new"))
    put(vault, "Agent/Inbox/.hidden.md", note_text("new"))

    assert store.poll() == []
    assert not (vault / "Agent/Tasks").exists() or list((vault / "Agent/Tasks").iterdir()) == []


@pytest.mark.parametrize(
    "text",
    ["---\nstatus: [\n---\n", "---\nstatus: new\n", "---\nstatus: new\n---\nno created\n"],
    ids=["bad-yaml", "unclosed", "invalid-fields"],
)
def test_corrupt_inbox_note_stays_in_inbox(
    vault: Path, store: MarkdownTaskStore, text: str
) -> None:
    put(vault, "Agent/Inbox/bad.md", text)

    assert store.poll() == []
    assert (vault / "Agent/Inbox/bad.md").exists()
    assert [s.path for s in store.skipped] == ["Agent/Inbox/bad.md"]


# --- poll: selection -----------------------------------------------------------------------


def test_uncommitted_inbox_note_waits(vault: Path) -> None:
    vault.mkdir()
    text = note_text("new")
    put(vault, "Agent/Inbox/a.md", text)
    put(vault, "Agent/Inbox/b.md", note_text("new"))
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW,
        is_committed=lambda rel: rel != "Agent/Inbox/a.md",
        namer=FakeNamer(),
    )

    tasks = store.poll()

    assert read(vault / "Agent/Inbox/a.md") == text
    assert [t.id for t in tasks] == [PICKED]
    assert store.touched_paths() == ["Agent/Inbox/b.md", PICKED]
    assert store.skipped == []


def test_waiting_inbox_note_picked_up_once_committed(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Inbox/a.md", note_text("new"))
    committed: set[str] = set()
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=committed.__contains__, namer=FakeNamer()
    )

    assert store.poll() == []
    committed.add("Agent/Inbox/a.md")
    tasks = store.poll()

    assert [t.id for t in tasks] == [PICKED]
    assert not (vault / "Agent/Inbox/a.md").exists()


def test_predicate_asked_only_for_new_inbox_notes(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Inbox/approved.md", note_text("approved"))
    put(vault, "Agent/Inbox/bad.md", "---\nstatus: [\n---\n")
    put(vault, "Agent/Inbox/new.md", note_text("new"))
    put(vault, "Agent/Inbox/plain.md", "a request\n")
    asked: list[str] = []

    def is_committed(rel: str) -> bool:
        asked.append(rel)
        return True

    MarkdownTaskStore(vault, clock=lambda: NOW, is_committed=is_committed, namer=FakeNamer()).poll()

    assert asked == ["Agent/Inbox/new.md", "Agent/Inbox/plain.md"]


# --- plain inbox notes (no frontmatter) ---------------------------------------------------


def test_plain_inbox_note_becomes_new_task(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Inbox/init.md", "tell me what skills do you have\n")

    tasks = store.poll()

    assert [(t.id, t.status, t.created) for t in tasks] == [(PLAIN, TaskStatus.NEW, NOW)]
    assert tasks[0].body == "tell me what skills do you have"
    assert not (vault / "Agent/Inbox/init.md").exists()
    assert store.touched_paths() == ["Agent/Inbox/init.md", PLAIN]
    assert store.skipped == []


def test_plain_inbox_note_text_is_kept(vault: Path, store: MarkdownTaskStore) -> None:
    text = "# Master it\r\n\r\nLoud, please.  \r\n"
    put(vault, "Agent/Inbox/m.md", text)

    store.poll()

    assert read(vault / PLAIN) == note.add_frontmatter(text, created=NOW)
    assert not list((vault / DAY).glob(".*"))


def test_plain_inbox_note_overwrites_nothing(vault: Path, store: MarkdownTaskStore) -> None:
    existing = put(vault, "Agent/Tasks/init.md", note_text("done"))
    put(vault, "Agent/Inbox/init.md", "again\n")

    store.poll()

    assert read(existing) == note_text("done")
    assert read(vault / PLAIN).endswith("---\nagain\n")


def test_uncommitted_plain_inbox_note_waits(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Inbox/init.md", "hello\n")
    committed: set[str] = set()
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=committed.__contains__, namer=FakeNamer()
    )

    assert store.poll() == []
    assert (vault / "Agent/Inbox/init.md").exists()
    assert store.touched_paths() == []
    assert store.skipped == []

    committed.add("Agent/Inbox/init.md")

    assert [t.id for t in store.poll()] == [PLAIN]


def test_blank_plain_inbox_note_is_ignored(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Inbox/empty.md", "\n  \n")

    assert store.poll() == []
    assert (vault / "Agent/Inbox/empty.md").exists()
    assert store.touched_paths() == []
    assert store.skipped == []


def test_undecodable_inbox_note_is_skipped(vault: Path, store: MarkdownTaskStore) -> None:
    vault.joinpath("Agent/Inbox").mkdir(parents=True)
    (vault / "Agent/Inbox/bin.md").write_bytes(b"\xff\xfe not text\n")

    assert store.poll() == []
    assert (vault / "Agent/Inbox/bin.md").exists()
    assert [s.path for s in store.skipped] == ["Agent/Inbox/bin.md"]


def test_plain_inbox_note_logs_pickup(
    vault: Path, store: MarkdownTaskStore, caplog: pytest.LogCaptureFixture
) -> None:
    put(vault, "Agent/Inbox/init.md", "hi\n")

    with caplog.at_level(logging.INFO, logger="claudechestra.vault.store"):
        store.poll()

    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("INFO", f"picked up Agent/Inbox/init.md as {PLAIN} (no frontmatter; added)")
    ]


def test_poll_returns_actionable_statuses_only(vault: Path, store: MarkdownTaskStore) -> None:
    for status in TaskStatus:
        put(vault, f"Agent/Tasks/{status.value}.md", note_text(status.value))

    statuses = {t.status for t in store.poll()}

    assert statuses == {
        TaskStatus.NEW,
        TaskStatus.APPROVED,
        TaskStatus.REJECTED,
        TaskStatus.RUNNING,
    }


def test_corrupt_note_does_not_stop_poll(
    vault: Path, store: MarkdownTaskStore, caplog: pytest.LogCaptureFixture
) -> None:
    put(vault, "Agent/Tasks/a_nofm.md", "just text\n")
    put(vault, "Agent/Tasks/b_yaml.md", "---\nstatus: [new\n---\n# x\n")
    (vault / "Agent/Tasks/c_bytes.md").write_bytes(b"---\nstatus: new\n\xff\xfe\n---\n")
    put(vault, "Agent/Tasks/d_good.md", note_text("new"))

    with caplog.at_level(logging.WARNING):
        tasks = store.poll()

    assert [t.id for t in tasks] == ["Agent/Tasks/d_good.md"]
    assert [s.path for s in store.skipped] == [
        "Agent/Tasks/a_nofm.md",
        "Agent/Tasks/b_yaml.md",
        "Agent/Tasks/c_bytes.md",
    ]
    assert all(s.reason for s in store.skipped)
    assert "a_nofm.md" in caplog.text


def test_skipped_is_reset_each_poll(vault: Path, store: MarkdownTaskStore) -> None:
    bad = put(vault, "Agent/Tasks/bad.md", "x\n")
    store.poll()
    bad.unlink()

    store.poll()

    assert store.skipped == []


def test_poll_on_empty_vault(store: MarkdownTaskStore) -> None:
    assert store.poll() == []


# --- get / update / append_section / read_section ------------------------------------------


def test_update_then_get_round_trip(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))

    store.update("Agent/Tasks/x.md", status=TaskStatus.PLANNED, run_id="r-1", plan_sha="abc123")
    task = store.get("Agent/Tasks/x.md")

    assert (task.status, task.run_id, task.plan_sha) == (TaskStatus.PLANNED, "r-1", "abc123")
    assert store.touched_paths() == ["Agent/Tasks/x.md"]


@pytest.mark.parametrize("name", ["owner_keys.md", "iphone_crlf.md"])
def test_update_preserves_owner_text(vault: Path, store: MarkdownTaskStore, name: str) -> None:
    original = fixture(name)
    path = put(vault, "Agent/Tasks/x.md", original)

    store.update("Agent/Tasks/x.md", status=TaskStatus.RUNNING)

    assert read(path) == note.set_fields(original, status=TaskStatus.RUNNING)


def test_update_without_change_writes_nothing(vault: Path, store: MarkdownTaskStore) -> None:
    path = put(vault, "Agent/Tasks/x.md", note_text("new"))
    age(path, 3)
    before = path.stat().st_mtime

    store.update("Agent/Tasks/x.md")
    store.update("Agent/Tasks/x.md", status=TaskStatus.NEW)

    assert path.stat().st_mtime == before
    assert store.touched_paths() == []


def test_append_section_writes_and_replaces(vault: Path, store: MarkdownTaskStore) -> None:
    path = put(vault, "Agent/Tasks/x.md", note_text("new"))

    store.append_section("Agent/Tasks/x.md", "Plan", "first plan")
    store.append_section("Agent/Tasks/x.md", "Plan", "second plan")
    store.append_section("Agent/Tasks/x.md", "Result", "all good")

    text = read(path)
    assert (note.read_section(text, "Plan") or "").strip() == "second plan"
    assert (note.read_section(text, "Result") or "").strip() == "all good"


def test_append_section_rejects_unknown_section(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))

    with pytest.raises(ValueError, match="section must be"):
        store.append_section("Agent/Tasks/x.md", "Notes", "x")


def test_read_section_returns_raw_text_or_none(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))
    store.append_section("Agent/Tasks/x.md", "Plan", "the plan")
    put(vault, "Agent/Tasks/y.md", fixture("no_plan.md"))

    text = read(vault / "Agent/Tasks/x.md")
    assert store.read_section("Agent/Tasks/x.md", "Plan") == note.read_section(text, "Plan")
    assert store.read_section("Agent/Tasks/y.md", "Result") is None
    with pytest.raises(ValueError, match="section must be"):
        store.read_section("Agent/Tasks/x.md", "Notes")
    with pytest.raises(TaskIdError):
        store.read_section("../x.md", "Plan")


def test_failed_write_leaves_note_intact(vault: Path, store: MarkdownTaskStore) -> None:
    original = note_text("new")
    path = put(vault, "Agent/Tasks/x.md", original)

    with pytest.raises(ValueError, match="headings"):
        store.append_section("Agent/Tasks/x.md", "Plan", "## not allowed")

    assert read(path) == original
    assert leftovers(vault / "Agent/Tasks") == []
    assert store.touched_paths() == []


def test_write_error_removes_temp_file(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))
    (vault / "Agent/Tasks/x.md").unlink()
    (vault / "Agent/Tasks/x.md").mkdir()  # os.replace onto a directory fails

    with pytest.raises(IsADirectoryError):
        store._write("Agent/Tasks/x.md", "text")

    assert leftovers(vault / "Agent/Tasks") == []


def test_write_leaves_no_temp_file(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))

    store.update("Agent/Tasks/x.md", status=TaskStatus.PLANNED)

    assert leftovers(vault / "Agent/Tasks") == []


def test_get_missing_raises_file_not_found(store: MarkdownTaskStore) -> None:
    with pytest.raises(FileNotFoundError):
        store.get("Agent/Tasks/missing.md")


@pytest.mark.parametrize(
    "task_id",
    [
        "../x.md",
        "Agent/Tasks/../../KB/x.md",
        "Agent/Tasks/../Inbox/x.md",
        "/abs/Agent/Tasks/x.md",
        "Agent/Inbox/x.md",
        "KB/x.md",
        "Agent/Tasks/sub/x.md",
        "Agent/Tasks/x.txt",
        "Agent/Tasks/.md",
        "Agent\\Tasks\\x.md",
        "Agent/Tasks/..\\x.md",
        "",
        "Agent/Tasks/2026-12-20/sub/x.md",
        "Agent/Tasks/notadate/x.md",
        "Agent/Tasks/2026-12-20/../x.md",
        "Agent/Tasks/2026-13-45x/x.md",
        "Agent/Tasks/2026-12-20/.x.md",
        "Agent/Archive/2026-12-20/x.md",
    ],
)
def test_bad_task_id_raises(vault: Path, store: MarkdownTaskStore, task_id: str) -> None:
    with pytest.raises(TaskIdError):
        store.get(task_id)
    with pytest.raises(TaskIdError):
        store.update(task_id, status=TaskStatus.DONE)
    with pytest.raises(TaskIdError):
        store.append_section(task_id, "Plan", "x")


def test_symlink_out_of_tasks_raises(tmp_path: Path, vault: Path, store: MarkdownTaskStore) -> None:
    outside = put(tmp_path, "outside.md", note_text("new"))
    (vault / "Agent/Tasks").mkdir(parents=True)
    (vault / "Agent/Tasks/link.md").symlink_to(outside)

    with pytest.raises(TaskIdError):
        store.get("Agent/Tasks/link.md")
    with pytest.raises(TaskIdError):
        store.update("Agent/Tasks/link.md", status=TaskStatus.DONE)
    assert read(outside) == note_text("new")


def test_symlinked_tasks_folder_raises(
    tmp_path: Path, vault: Path, store: MarkdownTaskStore
) -> None:
    elsewhere = tmp_path / "elsewhere"
    put(elsewhere, "x.md", note_text("new"))
    (vault / "Agent").mkdir(parents=True)
    (vault / "Agent/Tasks").symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(TaskIdError):
        store.get("Agent/Tasks/x.md")


# --- archive -------------------------------------------------------------------------------


def test_archive_moves_only_old_finished_tasks(vault: Path, store: MarkdownTaskStore) -> None:
    for status in TaskStatus:
        age(put(vault, f"Agent/Tasks/old_{status.value}.md", note_text(status.value)), 8)
        age(put(vault, f"Agent/Tasks/young_{status.value}.md", note_text(status.value)), 6)

    moved = store.archive()

    assert moved == [
        "Agent/Archive/2026-12-12/old_done.md",
        "Agent/Archive/2026-12-12/old_failed.md",
        "Agent/Archive/2026-12-12/old_rejected.md",
    ]
    remaining = sorted(p.name for p in (vault / "Agent/Tasks").iterdir())
    assert "old_done.md" not in remaining
    assert len(remaining) == 2 * len(TaskStatus) - 3


def test_archive_uses_injected_clock(vault: Path, store: MarkdownTaskStore) -> None:
    path = put(vault, "Agent/Tasks/x.md", note_text("done"))
    age(path, 0)

    assert store.archive(NOW + timedelta(days=6)) == []
    assert store.archive(NOW + timedelta(days=8)) == ["Agent/Archive/2026-12-20/x.md"]


def test_archive_default_now_comes_from_clock(vault: Path) -> None:
    vault.mkdir()
    path = put(vault, "Agent/Tasks/x.md", note_text("rejected"))
    age(path, 0)
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW + timedelta(days=8),
        is_committed=always_committed,
        namer=FakeNamer(),
    )

    assert store.archive() == ["Agent/Archive/2026-12-20/x.md"]


def test_archive_name_clash_gets_suffix(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Archive/2026-12-12/x.md", "older archive\n")
    age(put(vault, "Agent/Tasks/x.md", note_text("done")), 8)

    assert store.archive() == ["Agent/Archive/2026-12-12/x-2.md"]
    assert read(vault / "Agent/Archive/2026-12-12/x.md") == "older archive\n"


def test_archive_skips_corrupt_notes(vault: Path, store: MarkdownTaskStore) -> None:
    age(put(vault, "Agent/Tasks/bad.md", "nope\n"), 30)

    assert store.archive() == []
    assert (vault / "Agent/Tasks/bad.md").exists()
    assert [s.path for s in store.skipped] == ["Agent/Tasks/bad.md"]


# --- touched paths -------------------------------------------------------------------------


def test_touched_paths_lists_both_sides_of_move(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Inbox/a.md", note_text("new"))
    age(put(vault, "Agent/Tasks/b.md", note_text("done")), 8)

    store.poll()
    store.archive()

    assert store.touched_paths() == [
        "Agent/Inbox/a.md",
        PICKED,
        "Agent/Tasks/b.md",
        "Agent/Archive/2026-12-12/b.md",
    ]


def test_touched_paths_dedup_and_reset(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/x.md", note_text("new"))
    store.update("Agent/Tasks/x.md", status=TaskStatus.PLANNED)
    store.append_section("Agent/Tasks/x.md", "Plan", "p")

    assert store.touched_paths() == ["Agent/Tasks/x.md"]
    store.reset_touched()
    assert store.touched_paths() == []


# --- protocols -----------------------------------------------------------------------------


def test_conforms_to_protocols(store: MarkdownTaskStore) -> None:
    source: TaskSource = store
    tasks: TaskStore = store
    assert source.poll() == []
    assert tasks is store


# --- held: task notes with uncommitted owner edits -----------------------------------------


def committed_except(*paths: str) -> Callable[[str], bool]:
    return lambda rel: rel not in paths


def test_uncommitted_task_note_is_held_and_not_returned(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Tasks/a.md", note_text("approved"))
    put(vault, "Agent/Tasks/b.md", note_text("approved"))
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW,
        is_committed=committed_except("Agent/Tasks/a.md"),
        namer=FakeNamer(),
    )

    assert [t.id for t in store.poll()] == ["Agent/Tasks/b.md"]
    assert store.held == ["Agent/Tasks/a.md"]


def test_held_is_reset_each_poll(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Tasks/a.md", note_text("approved"))
    uncommitted = {"Agent/Tasks/a.md"}
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=lambda r: r not in uncommitted, namer=FakeNamer()
    )
    store.poll()

    uncommitted.clear()

    assert [t.id for t in store.poll()] == ["Agent/Tasks/a.md"]
    assert store.held == []


def test_note_moved_from_inbox_is_not_held(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Inbox/x.md", note_text("new"))
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW,
        is_committed=lambda rel: rel == "Agent/Inbox/x.md",
        namer=FakeNamer(),
    )

    assert [t.id for t in store.poll()] == [PICKED]
    assert store.held == []


def test_agent_touched_note_is_not_held(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Tasks/a.md", note_text("new"))
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=lambda _: False, namer=FakeNamer()
    )
    store.update("Agent/Tasks/a.md", status=TaskStatus.APPROVED)  # agent's own, uncommitted

    assert [t.id for t in store.poll()] == ["Agent/Tasks/a.md"]
    assert store.held == []


def test_non_actionable_notes_are_not_checked(vault: Path) -> None:
    vault.mkdir()
    for status in ("planned", "done", "failed", "approved"):
        put(vault, f"Agent/Tasks/{status}.md", note_text(status))
    asked: list[str] = []

    def is_committed(rel: str) -> bool:
        asked.append(rel)
        return True

    MarkdownTaskStore(vault, clock=lambda: NOW, is_committed=is_committed, namer=FakeNamer()).poll()

    assert asked == ["Agent/Tasks/approved.md"]


def test_archive_skips_uncommitted_untouched_notes(vault: Path) -> None:
    vault.mkdir()
    for name in ("a", "b"):
        age(put(vault, f"Agent/Tasks/{name}.md", note_text("done")), days=8)
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW,
        is_committed=committed_except("Agent/Tasks/a.md"),
        namer=FakeNamer(),
    )

    assert store.archive() == ["Agent/Archive/2026-12-12/b.md"]
    assert (vault / "Agent/Tasks/a.md").exists()


def test_archive_moves_agent_touched_uncommitted_note(vault: Path) -> None:
    vault.mkdir()
    put(vault, "Agent/Tasks/a.md", note_text("approved"))
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=lambda _: False, namer=FakeNamer()
    )
    store.update("Agent/Tasks/a.md", status=TaskStatus.DONE)
    age(vault / "Agent/Tasks/a.md", days=8)

    assert store.archive() == ["Agent/Archive/2026-12-12/a.md"]


# --- pickup names: Agent/Tasks/<pickup day>/<number>-<created>-<slug>.md --------------------


def test_plain_note_gets_dated_numbered_claude_name(vault: Path, namer: FakeNamer) -> None:
    vault.mkdir()
    namer.slug = "skills-and-intro"
    store = MarkdownTaskStore(vault, clock=lambda: NOW, is_committed=always_committed, namer=namer)
    put(vault, "Agent/Inbox/init.md", "tell me what skills do you have\n")

    tasks = store.poll()

    target = f"{DAY}/0001-20261220-1200-skills-and-intro.md"
    assert [t.id for t in tasks] == [target]
    assert "init" not in target
    assert store.touched_paths() == ["Agent/Inbox/init.md", target]
    assert namer.calls == [("init", "tell me what skills do you have")]


def test_templated_note_named_from_created_and_moved_unchanged(
    vault: Path, store: MarkdownTaskStore
) -> None:
    text = note_text("new", "Master the beat")
    put(vault, "Agent/Inbox/x.md", text)

    [task] = store.poll()

    assert task.id == f"{DAY}/0001-20261205-2110-slug.md"
    assert read(vault / task.id) == text
    assert not (vault / "Agent/Inbox/x.md").exists()


def test_number_follows_highest_in_tasks_and_archive(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Archive/2026-12-01/0004-20261201-0900-old.md", note_text("done"))
    put(vault, "Agent/Tasks/2026-12-10/0009-20261210-0900-mid.md", note_text("planned"))
    put(vault, "Agent/Tasks/legacy.md", note_text("planned"))
    put(vault, "Agent/Inbox/a.md", note_text("new", "A"))
    put(vault, "Agent/Inbox/b.md", note_text("new", "B"))

    store.poll()

    assert sorted(p.name for p in (vault / DAY).iterdir()) == [
        "0010-20261205-2110-slug.md",
        "0011-20261205-2110-slug.md",
    ]
    assert store.get(f"{DAY}/0010-20261205-2110-slug.md").title == "A"


def test_unsafe_claude_slug_is_cleaned(
    vault: Path, namer: FakeNamer, store: MarkdownTaskStore
) -> None:
    namer.slug = "../../x  Y/"
    put(vault, "Agent/Inbox/a.md", "do it\n")

    [task] = store.poll()

    assert task.id == f"{DAY}/0001-20261220-1200-x-y.md"


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("# Master beat 042\n\nLoud.\n", "master-beat-042"),
        ("tell me what skills you have today please\n", "tell-me-what-skills-you"),
        ("???\n", "task"),
    ],
    ids=["title", "body", "nothing-usable"],
)
def test_namer_failure_falls_back_to_title_then_body(
    vault: Path, text: str, slug: str, caplog: pytest.LogCaptureFixture
) -> None:
    vault.mkdir()
    store = MarkdownTaskStore(
        vault, clock=lambda: NOW, is_committed=always_committed, namer=FakeNamer(fail=True)
    )
    put(vault, "Agent/Inbox/init.md", text)

    with caplog.at_level(logging.WARNING, logger="claudechestra.vault.store"):
        [task] = store.poll()

    assert task.id == f"{DAY}/0001-20261220-1200-{slug}.md"
    assert "Agent/Inbox/init.md" in caplog.text


def test_empty_claude_slug_falls_back(
    vault: Path, namer: FakeNamer, store: MarkdownTaskStore
) -> None:
    namer.slug = "!!!"
    put(vault, "Agent/Inbox/a.md", "# Backup photos\n")

    [task] = store.poll()

    assert task.id == f"{DAY}/0001-20261220-1200-backup-photos.md"


def test_namer_only_asked_for_notes_being_picked_up(vault: Path, namer: FakeNamer) -> None:
    vault.mkdir()
    put(vault, "Agent/Inbox/blank.md", "\n")
    put(vault, "Agent/Inbox/broken.md", "---\nstatus: [\n---\n")
    put(vault, "Agent/Inbox/planned.md", note_text("planned"))
    put(vault, "Agent/Inbox/waiting.md", "later\n")
    put(vault, "Agent/Inbox/go.md", "now\n")
    store = MarkdownTaskStore(
        vault,
        clock=lambda: NOW,
        is_committed=lambda rel: rel != "Agent/Inbox/waiting.md",
        namer=namer,
    )

    store.poll()

    assert namer.calls == [("go", "now")]


def test_pickup_log_names_both_paths(
    vault: Path, store: MarkdownTaskStore, caplog: pytest.LogCaptureFixture
) -> None:
    put(vault, "Agent/Inbox/x.md", note_text("new"))

    with caplog.at_level(logging.INFO, logger="claudechestra.vault.store"):
        store.poll()

    assert f"picked up Agent/Inbox/x.md as {DAY}/0001-20261205-2110-slug.md" in caplog.text


# --- day folders: listing, ids, archive ---------------------------------------------------


def test_poll_lists_day_folders_and_legacy_notes(vault: Path, store: MarkdownTaskStore) -> None:
    put(vault, "Agent/Tasks/2026-12-20/0002-20261220-1200-b.md", note_text("approved"))
    put(vault, "Agent/Tasks/2026-12-19/0001-20261219-1200-a.md", note_text("new"))
    put(vault, "Agent/Tasks/legacy.md", note_text("new"))
    put(vault, "Agent/Tasks/misc/x.md", note_text("new"))
    put(vault, "Agent/Tasks/2026-12-20/sub/y.md", note_text("new"))

    assert [t.id for t in store.poll()] == [
        "Agent/Tasks/legacy.md",
        "Agent/Tasks/2026-12-19/0001-20261219-1200-a.md",
        "Agent/Tasks/2026-12-20/0002-20261220-1200-b.md",
    ]


def test_dated_note_can_be_read_and_updated(vault: Path, store: MarkdownTaskStore) -> None:
    task_id = "Agent/Tasks/2026-12-20/0001-20261220-1200-a.md"
    put(vault, task_id, note_text("new"))

    store.update(task_id, status=TaskStatus.PLANNED)

    assert store.get(task_id).status is TaskStatus.PLANNED
    assert store.touched_paths() == [task_id]


def test_symlinked_day_folder_is_refused_and_not_listed(
    tmp_path: Path, vault: Path, store: MarkdownTaskStore
) -> None:
    elsewhere = tmp_path / "elsewhere"
    put(elsewhere, "x.md", note_text("new"))
    (vault / "Agent/Tasks").mkdir(parents=True)
    (vault / "Agent/Tasks/2026-12-20").symlink_to(elsewhere, target_is_directory=True)

    assert store.poll() == []
    with pytest.raises(TaskIdError):
        store.get("Agent/Tasks/2026-12-20/x.md")


def test_archive_keeps_day_folder_and_removes_empty_one(
    vault: Path, store: MarkdownTaskStore
) -> None:
    rel = "Agent/Tasks/2026-12-01/0001-20261201-0900-a.md"
    age(put(vault, rel, note_text("done")), 8)

    assert store.archive() == ["Agent/Archive/2026-12-01/0001-20261201-0900-a.md"]
    assert not (vault / "Agent/Tasks/2026-12-01").exists()
    assert (vault / "Agent/Tasks").is_dir()


def test_archive_keeps_day_folder_with_other_notes(vault: Path, store: MarkdownTaskStore) -> None:
    age(put(vault, "Agent/Tasks/2026-12-01/0001-a.md", note_text("done")), 8)
    put(vault, "Agent/Tasks/2026-12-01/0002-b.md", note_text("planned"))

    store.archive()

    assert (vault / "Agent/Tasks/2026-12-01/0002-b.md").exists()
