"""Tag management: ``notes.list_tags``, ``notes.find_untagged`` and ``notes.rename_tag``."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from claudechestra.notes.skills import (
    FindUntagged,
    FindUntaggedInputs,
    ListTags,
    ListTagsInputs,
    RenameTag,
    RenameTagInputs,
)
from tests.notes.env import Env


def put(env: Env, path: str, text: str) -> None:
    target = env.kb_root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def notes(env: Env) -> Env:
    put(env, "notes/a.md", "---\ntags: [ideas, todo]\n---\n# A\n\n#ideas again inline\n")
    put(env, "notes/b.md", "---\ntags:\n  - ideas\n  - project/claudechestra\n---\n# B\n")
    put(env, "notes/c.md", "# C\n\nOnly inline #todo here.\n")
    put(env, "notes/d.md", "# D\n\nNo tags at all.\n")
    put(env, "personal/p.md", "---\ntags: [ideas, personal]\n---\n# P\n")
    put(env, "personal/q.md", "# Q\n")
    return env


# --- notes.list_tags --------------------------------------------------------------------------


def list_tags(env: Env, **inputs: object) -> str:
    skill = ListTags()
    assert skill.risk == "read"
    result = skill.run(env.ctx, ListTagsInputs.model_validate(inputs))
    assert result.outputs == []
    return result.message


def test_list_tags_counts_each_tag_once_per_note_sorted_by_count(notes: Env) -> None:
    assert list_tags(notes) == (
        "3 tags in KB/notes/:\n"
        "- ideas — 2 notes\n"
        "- todo — 2 notes\n"
        "- project/claudechestra — 1 note"
    )


def test_list_tags_whole_kb(notes: Env) -> None:
    assert list_tags(notes, scope=None) == (
        "4 tags in KB/:\n"
        "- ideas — 3 notes\n"
        "- todo — 2 notes\n"
        "- personal — 1 note\n"
        "- project/claudechestra — 1 note"
    )


def test_list_tags_nested_tags_count_on_their_own(env: Env) -> None:
    put(env, "notes/x.md", "---\ntags: [project, project/x]\n---\n")
    assert list_tags(env) == "2 tags in KB/notes/:\n- project — 1 note\n- project/x — 1 note"


def test_list_tags_none(env: Env) -> None:
    put(env, "notes/x.md", "# X\n")
    assert list_tags(env) == "No tags found."
    assert list_tags(env, scope="missing") == "No tags found."


def test_list_tags_writes_nothing(notes: Env) -> None:
    before = snapshot(notes.kb_root)
    list_tags(notes)
    assert snapshot(notes.kb_root) == before
    assert notes.kb.touched_paths() == []


# --- notes.find_untagged ----------------------------------------------------------------------


def find_untagged(env: Env, **inputs: object) -> str:
    skill = FindUntagged()
    assert skill.risk == "read"
    result = skill.run(env.ctx, FindUntaggedInputs.model_validate(inputs))
    assert result.outputs == []
    return result.message


def test_find_untagged_lists_notes_without_any_tag(notes: Env) -> None:
    assert find_untagged(notes) == "1 untagged note in KB/notes/:\n- KB/notes/d.md — D"


def test_find_untagged_whole_kb(notes: Env) -> None:
    assert find_untagged(notes, scope=None) == (
        "2 untagged notes in KB/:\n- KB/notes/d.md — D\n- KB/personal/q.md — Q"
    )


def test_find_untagged_none(env: Env) -> None:
    put(env, "notes/x.md", "#tagged\n")
    assert find_untagged(env) == "Every note has tags."


def test_find_untagged_writes_nothing(notes: Env) -> None:
    before = snapshot(notes.kb_root)
    find_untagged(notes)
    assert snapshot(notes.kb_root) == before


# --- notes.rename_tag -------------------------------------------------------------------------


def rename(env: Env, **inputs: object) -> tuple[list[str], str]:
    skill = RenameTag()
    assert skill.risk == "write"
    parsed = RenameTagInputs.model_validate(inputs)
    result = skill.run(env.ctx, parsed)
    assert skill.preview(parsed, env.out).outputs == result.outputs
    return result.outputs, result.message


def test_rename_renames_in_every_listed_note(notes: Env) -> None:
    outputs, message = rename(notes, old="ideas", new="idea", paths=["notes/a.md", "notes/b.md"])
    assert outputs == ["KB/notes/a.md", "KB/notes/b.md"]
    assert notes.kb.read("notes/a.md") == (
        "---\ntags: [idea, todo]\n---\n# A\n\n#ideas again inline\n"
    )
    assert notes.kb.read("notes/b.md") == (
        "---\ntags:\n  - idea\n  - project/claudechestra\n---\n# B\n"
    )
    assert message.startswith("Renamed tag 'ideas' to 'idea' in 2 notes:\n- KB/notes/a.md")


def test_rename_reports_inline_tags_and_notes_left_out(notes: Env) -> None:
    put(notes, "notes/e.md", "Only #ideas inline.\n")
    _, message = rename(notes, old="ideas", new="idea", paths=["notes/a.md"])
    assert "Inline #ideas left in the text of: KB/notes/a.md" in message
    assert "Not in this step, still tagged ideas: KB/notes/b.md, KB/notes/e.md" in message
    assert "personal" not in message
    assert "  - ideas\n" in notes.kb.read("notes/b.md")
    assert notes.kb.touched_paths() == ["KB/notes/a.md"]


def test_rename_merges_into_existing_tag(notes: Env) -> None:
    rename(notes, old="ideas", new="todo", paths=["notes/a.md"])
    assert notes.kb.read("notes/a.md").startswith("---\ntags: [todo]\n---\n")


def test_rename_inputs_are_normalized_and_paths_deduplicated(notes: Env) -> None:
    outputs, _ = rename(notes, old="#Ideas", new="Idea", paths=["notes/a.md", "notes/a.md"])
    assert outputs == ["KB/notes/a.md"]
    assert notes.kb.read("notes/a.md").startswith("---\ntags: [idea, todo]")


@pytest.mark.parametrize(
    ("paths", "error", "match"),
    [
        (["notes/a.md", "notes/c.md"], ValueError, "KB/notes/c.md: no frontmatter tag 'ideas'"),
        (["notes/a.md", "notes/gone.md"], FileNotFoundError, "notes/gone.md"),
    ],
)
def test_rename_is_all_or_nothing(
    notes: Env, paths: list[str], error: type[Exception], match: str
) -> None:
    before = snapshot(notes.kb_root)
    with pytest.raises(error, match=match):
        RenameTag().run(
            notes.ctx, RenameTagInputs.model_validate({"old": "ideas", "new": "x", "paths": paths})
        )
    assert snapshot(notes.kb_root) == before
    assert notes.kb.touched_paths() == []


@pytest.mark.parametrize(
    "inputs",
    [
        {"old": "ideas", "new": "#Ideas", "paths": ["notes/a.md"]},
        {"old": "a.b", "new": "x", "paths": ["notes/a.md"]},
        {"old": "", "new": "x", "paths": ["notes/a.md"]},
        {"old": "ideas", "new": "x", "paths": []},
        {"old": "ideas", "new": "x", "paths": ["personal/p.md"]},
        {"old": "ideas", "new": "x", "paths": ["notes/../personal/p.md"]},
        {"old": "ideas", "new": "x", "paths": ["notes/a.txt"]},
        {"old": "ideas", "new": "x", "paths": [f"notes/{i}.md" for i in range(51)]},
    ],
)
def test_rename_rejects_bad_inputs(inputs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        RenameTagInputs.model_validate(inputs)


def test_read_only_skills_preview_no_outputs_or_commands(env: Env) -> None:
    assert ListTags().preview(ListTagsInputs(), env.out).model_dump() == {
        "outputs": [],
        "commands": [],
    }
    assert FindUntagged().preview(FindUntaggedInputs(), env.out).model_dump() == {
        "outputs": [],
        "commands": [],
    }
