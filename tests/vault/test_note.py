import difflib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from claudechestra.models import TaskStatus
from claudechestra.vault.note import (
    PLAN_END,
    PLAN_START,
    NoteFormatError,
    add_frontmatter,
    has_frontmatter,
    parse_note,
    read_section,
    replace_section,
    set_fields,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    with (FIXTURES / name).open(encoding="utf-8", newline="") as f:
        return f.read()


def changed_lines(before: str, after: str) -> list[str]:
    """Lines removed or added between two texts, line endings kept."""
    diff = difflib.ndiff(before.splitlines(keepends=True), after.splitlines(keepends=True))
    return [line for line in diff if line[:2] in ("- ", "+ ")]


# --- parse_note ---------------------------------------------------------------------------


def test_parse_spec_example() -> None:
    task = parse_note("Agent/Tasks/master.md", fixture("spec_example.md"))

    assert task.id == "Agent/Tasks/master.md"
    assert task.title == "Master beat_042 for Bandcamp"
    assert task.body == "Master to -14 LUFS, 24-bit WAV and 320 MP3."
    assert task.status is TaskStatus.NEW
    assert task.created == datetime(2026, 12, 5, 21, 10)
    assert task.skill_hint == "audio"
    assert task.inputs == ["~/Music/Bounces/beat_042.wav"]
    assert task.run_id is None
    assert task.plan_sha is None
    assert task.owner_comment is None


def test_parse_ignores_owner_keys_and_comments() -> None:
    task = parse_note("t.md", fixture("owner_keys.md"))

    assert task.status is TaskStatus.PLANNED
    assert task.created == datetime(2026, 12, 5, 21, 10)
    assert task.inputs == ["~/Music/Bounces/beat_042.wav", "~/Music/Bounces/beat 043.wav"]
    assert task.run_id == "20261205-2110-a3f9"
    assert task.plan_sha == "abc123"
    assert task.skill_hint is None
    assert task.body == "Please keep the low end."


def test_parse_crlf_bom_without_trailing_newline() -> None:
    task = parse_note("t.md", fixture("iphone_crlf.md"))

    assert task.title == "Clean up Downloads"
    assert task.body == "Move old PDFs into Archive.\nKeep receipts."
    assert task.inputs == []
    assert task.skill_hint is None
    assert task.run_id is None


def test_parse_skips_fenced_headings() -> None:
    task = parse_note("t.md", fixture("code_fence.md"))

    assert task.title == "Write the release notes"
    assert task.body.startswith("Template to use:\n\n```markdown\n## Plan\n")
    assert task.body.endswith("## Notes\nOwner section that belongs to the body.")


def test_parse_note_without_sections() -> None:
    task = parse_note("t.md", fixture("no_plan.md"))

    assert task.title == "Rename the bounces"
    assert task.body == "Add the date prefix."
    assert task.owner_comment is None


def test_owner_comment_excludes_agent_plan_and_html_comments() -> None:
    task = parse_note("t.md", fixture("replan.md"))

    assert task.owner_comment == "Use -12 LUFS instead, and skip the MP3."


def test_owner_comment_only_when_status_new() -> None:
    text = fixture("replan.md").replace("status: new", "status: planned")

    assert parse_note("t.md", text).owner_comment is None


def test_owner_comment_unterminated_plan_marker_hides_rest_of_section() -> None:
    text = (
        "---\nstatus: new\ncreated: 2026-12-05T21:10\n---\n# T\n\n"
        f"## Plan\nredo it\n{PLAN_START}\nold plan\n\n## Result\n"
    )

    assert parse_note("t.md", text).owner_comment == "redo it"


def test_title_falls_back_to_file_stem() -> None:
    text = "---\nstatus: new\ncreated: 2026-12-05T21:10\n---\nJust a request.\n"

    task = parse_note("Agent/Inbox/buy-strings.md", text)

    assert task.title == "buy-strings"
    assert task.body == "Just a request."


def test_numeric_looking_ids_are_read_as_strings() -> None:
    text = "---\nstatus: planned\ncreated: 2026-12-05T21:10\nplan_sha: 1234567\n---\n# T\n"

    assert parse_note("t.md", text).plan_sha == "1234567"


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("# No frontmatter\n", id="no-frontmatter"),
        pytest.param("---\nstatus: new\n# T\n", id="unclosed"),
        pytest.param("---\nstatus: [new\n---\n# T\n", id="bad-yaml"),
        pytest.param("---\n- a\n- b\n---\n# T\n", id="not-a-mapping"),
        pytest.param("---\n---\n# T\n", id="empty"),
        pytest.param("---\nstatus: new\nstatus: done\ncreated: 2026-12-05\n---\n", id="dup-key"),
        pytest.param("---\ncreated: 2026-12-05T21:10\n---\n# T\n", id="no-status"),
        pytest.param("---\nstatus: maybe\ncreated: 2026-12-05T21:10\n---\n# T\n", id="bad-status"),
    ],
)
def test_parse_rejects_bad_notes(text: str) -> None:
    with pytest.raises(NoteFormatError):
        parse_note("t.md", text)


# --- set_fields ---------------------------------------------------------------------------


def test_set_status_changes_exactly_one_line() -> None:
    before = fixture("spec_example.md")

    after = set_fields(before, status=TaskStatus.PLANNED)

    assert changed_lines(before, after) == [
        "- status: new            # new | planned | approved | running | done | failed"
        " | rejected\n",
        "+ status: planned            # new | planned | approved | running | done | failed"
        " | rejected\n",
    ]


def test_set_all_fields_changes_only_their_lines() -> None:
    before = fixture("spec_example.md")

    after = set_fields(
        before, status=TaskStatus.PLANNED, run_id="20261205-2110-a3f9", plan_sha="9f2c01"
    )

    added = [line for line in changed_lines(before, after) if line.startswith("+ ")]
    assert added[1:] == ["+ run_id: 20261205-2110-a3f9\n", "+ plan_sha: 9f2c01\n"]
    assert len(changed_lines(before, after)) == 6
    task = parse_note("t.md", after)
    assert (task.status, task.run_id, task.plan_sha) == (
        TaskStatus.PLANNED,
        "20261205-2110-a3f9",
        "9f2c01",
    )


def test_set_fields_keeps_owner_keys_comments_and_order() -> None:
    before = fixture("owner_keys.md")

    after = set_fields(before, run_id="20261206-0900-beef")

    assert changed_lines(before, after) == [
        "- run_id: 20261205-2110-a3f9   # set by agent\n",
        "+ run_id: 20261206-0900-beef   # set by agent\n",
    ]


def test_set_fields_keeps_crlf_bom_and_missing_newline() -> None:
    before = fixture("iphone_crlf.md")

    after = set_fields(before, status=TaskStatus.PLANNED, run_id="20261206-0815-0a0a")

    assert after.startswith("﻿---\r\nstatus: planned\r\n")
    assert "run_id: 20261206-0815-0a0a\r\n" in after
    assert "\n" not in after.replace("\r\n", "")
    assert after.endswith("## Result")
    assert len(changed_lines(before, after)) == 4


def test_set_fields_adds_missing_key_before_closing_delimiter() -> None:
    before = fixture("no_plan.md")

    after = set_fields(before, plan_sha="9f2c")

    assert after == before.replace(
        "created: 2026-12-05T21:10\n", "created: 2026-12-05T21:10\nplan_sha: 9f2c\n"
    )


def test_set_fields_quotes_values_that_would_not_read_back_as_strings() -> None:
    after = set_fields(fixture("spec_example.md"), plan_sha="1234e567")

    assert 'plan_sha: "1234e567"\n' in after
    assert parse_note("t.md", after).plan_sha == "1234e567"


def test_set_fields_without_arguments_returns_text_unchanged() -> None:
    text = fixture("owner_keys.md")

    assert set_fields(text) == text


def test_set_fields_rejects_unsafe_values() -> None:
    with pytest.raises(ValueError, match="run_id"):
        set_fields(fixture("spec_example.md"), run_id="x # y")


def test_set_fields_rejects_bad_frontmatter() -> None:
    with pytest.raises(NoteFormatError):
        set_fields("# no frontmatter\n", status=TaskStatus.DONE)


def test_set_fields_refuses_fields_it_cannot_edit_in_place() -> None:
    text = "---\n{status: new, created: 2026-12-05T21:10}\n---\n# T\n"

    with pytest.raises(NoteFormatError, match="status"):
        set_fields(text, status=TaskStatus.PLANNED)


# --- read_section / replace_section -------------------------------------------------------


def test_read_section() -> None:
    text = fixture("spec_example.md")

    assert read_section(text, "Plan") == "<!-- agent writes here; status -> planned -->\n\n"
    assert read_section(text, "Result") == "<!-- agent writes outputs, links, errors -->\n"
    assert read_section(fixture("no_plan.md"), "Plan") is None


def test_read_section_ignores_fenced_headings() -> None:
    text = fixture("code_fence.md")

    assert read_section(text, "Plan") == "real plan\n\n"
    assert read_section(text, "Result") == "real result\n"


def test_replace_plan_keeps_result_and_everything_before() -> None:
    before = fixture("spec_example.md")
    head, _, _ = before.partition("## Plan\n")
    _, _, tail = before.partition("## Result\n")

    after = replace_section(before, "Plan", f"{PLAN_START}\nstep 1\n{PLAN_END}")

    assert after.startswith(head + "## Plan\n")
    assert after.endswith("## Result\n" + tail)
    assert read_section(after, "Plan") == f"{PLAN_START}\nstep 1\n{PLAN_END}\n\n"


def test_replace_last_section() -> None:
    before = fixture("spec_example.md")

    after = replace_section(before, "Result", "Done: beat_042.wav\n")

    assert after == before.replace(
        "<!-- agent writes outputs, links, errors -->\n", "Done: beat_042.wav\n"
    )


def test_replace_section_is_idempotent() -> None:
    once = replace_section(fixture("spec_example.md"), "Plan", "a plan")

    assert replace_section(once, "Plan", "a plan") == once


def test_missing_plan_is_inserted_before_result() -> None:
    head = "---\nstatus: new\ncreated: 2026-12-05T21:10\n---\n# T\n\nreq\n\n"
    before = head + "## Result\nr\n"

    after = replace_section(before, "Plan", "p")

    assert after == head + "## Plan\np\n\n## Result\nr\n"


def test_missing_section_is_appended() -> None:
    before = fixture("no_plan.md")

    after = replace_section(before, "Plan", "p")

    assert after == before + "\n## Plan\np\n"


def test_append_to_note_without_trailing_newline() -> None:
    before = "---\nstatus: new\ncreated: 2026-12-05T21:10\n---\n# T\nreq"

    assert replace_section(before, "Result", "r") == before + "\n\n## Result\nr\n"


def test_replace_section_keeps_crlf() -> None:
    before = fixture("iphone_crlf.md")

    after = replace_section(before, "Plan", "line one\nline two")

    assert "## Plan\r\nline one\r\nline two\r\n\r\n## Result" in after
    assert "\n" not in after.replace("\r\n", "")
    assert after.endswith("## Result")


def test_replace_section_rejects_content_with_section_headings() -> None:
    with pytest.raises(ValueError, match="heading"):
        replace_section(fixture("spec_example.md"), "Plan", "ok\n## Result\nsneaky")


def test_replace_section_allows_fenced_headings() -> None:
    content = "```\n## Result\n```"

    after = replace_section(fixture("spec_example.md"), "Plan", content)

    assert read_section(after, "Plan") == content + "\n\n"
    assert read_section(after, "Result") == "<!-- agent writes outputs, links, errors -->\n"


# --- plain notes: has_frontmatter / add_frontmatter -----------------------------------------

CREATED = datetime(2026, 12, 20, 12, 0)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("---\nstatus: new\n---\n", True),
        ("\ufeff---\nstatus: new\n---\n", True),
        ("--- \nstatus: new\n---\n", True),
        ("---\r\nstatus: new\r\n---\r\n", True),
        ("plain text\n", False),
        ("", False),
        ("# Title\n---\n", False),
    ],
)
def test_has_frontmatter(text: str, expected: bool) -> None:
    assert has_frontmatter(text) is expected


def test_add_frontmatter_makes_a_new_task() -> None:
    task = parse_note(
        "Agent/Tasks/init.md", add_frontmatter("tell me about yourself\n", created=CREATED)
    )

    assert task.status is TaskStatus.NEW
    assert task.created == CREATED
    assert task.body == "tell me about yourself"
    assert task.title == "init"


def test_add_frontmatter_keeps_text_byte_for_byte() -> None:
    text = "tell me  about\n\n  yourself  \n"

    assert (
        add_frontmatter(text, created=CREATED)
        == "---\nstatus: new\ncreated: 2026-12-20T12:00\n---\n" + text
    )


def test_add_frontmatter_uses_heading_as_title() -> None:
    text = add_frontmatter("# Master the beat\n\nDo it.\n", created=CREATED)

    task = parse_note("Agent/Tasks/x.md", text)

    assert task.title == "Master the beat"
    assert task.body == "Do it."


def test_add_frontmatter_keeps_crlf() -> None:
    text = "line one\r\nline two\r\n"

    assert (
        add_frontmatter(text, created=CREATED)
        == "---\r\nstatus: new\r\ncreated: 2026-12-20T12:00\r\n---\r\n" + text
    )


def test_add_frontmatter_drops_bom() -> None:
    result = add_frontmatter("\ufeffhello\n", created=CREATED)

    assert result == "---\nstatus: new\ncreated: 2026-12-20T12:00\n---\nhello\n"


def test_add_frontmatter_drops_seconds() -> None:
    result = add_frontmatter("hi\n", created=datetime(2026, 12, 20, 12, 0, 59, 500_000))

    assert "created: 2026-12-20T12:00\n" in result


def test_add_frontmatter_writes_local_wall_time() -> None:
    created = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    local = created.astimezone().strftime("%Y-%m-%dT%H:%M")

    assert f"created: {local}\n" in add_frontmatter("hi\n", created=created)


def test_add_frontmatter_refuses_existing_frontmatter() -> None:
    with pytest.raises(ValueError, match="already has frontmatter"):
        add_frontmatter("---\nstatus: new\n---\nhi\n", created=CREATED)
