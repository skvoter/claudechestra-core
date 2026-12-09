"""``notes.edit_note``: exact edits to one existing note under ``KB/notes/``."""

from typing import Any

import pytest
from pydantic import ValidationError
from ruamel.yaml import YAML

from claudechestra.notes.skills import EditNote, EditNoteInputs
from tests.notes.env import Env

PATH = "notes/list.md"
TEXT = "# Shopping\n\n- milk\n- bread\n"


def edit(env: Env, *edits: dict[str, Any], path: str = PATH) -> str:
    inputs = EditNoteInputs.model_validate({"path": path, "edits": list(edits)})
    result = EditNote().run(env.ctx, inputs)
    assert result.outputs == [f"KB/{path}"]
    return env.kb.read(path)


@pytest.fixture
def note(env: Env) -> Env:
    env.kb.write(PATH, TEXT)
    return env


def frontmatter(text: str) -> Any:
    return YAML(typ="safe").load(text.split("---")[1])


def test_replace_exact_text(note: Env) -> None:
    text = edit(note, {"op": "replace", "old_text": "- bread", "new_text": "- oat milk"})
    assert text == "# Shopping\n\n- milk\n- oat milk\n"


@pytest.mark.parametrize(("old", "why"), [("- eggs", "not found"), ("- ", "found 2 times")])
def test_replace_needs_exactly_one_match(note: Env, old: str, why: str) -> None:
    with pytest.raises(ValueError, match=f"edit 1 \\(replace\\): .*{why}"):
        edit(note, {"op": "replace", "old_text": old, "new_text": "x"})
    assert note.kb.read(PATH) == TEXT


def test_append_after_a_blank_line(note: Env) -> None:
    assert edit(note, {"op": "append", "text": "## Later\n- tea"}) == TEXT + "\n## Later\n- tea\n"


def test_append_to_note_without_trailing_newline(env: Env) -> None:
    env.kb.write(PATH, "a")
    assert edit(env, {"op": "append", "text": "b\n"}) == "a\n\nb\n"


def test_add_tags_creates_frontmatter(note: Env) -> None:
    text = edit(note, {"op": "add_tags", "tags": ["#Shopping", "home/kitchen"]})

    assert text == "---\ntags:\n  - shopping\n  - home/kitchen\n---\n" + TEXT
    assert frontmatter(text) == {"tags": ["shopping", "home/kitchen"]}


def test_add_tags_keeps_other_keys_and_existing_tags(env: Env) -> None:
    env.kb.write(PATH, "---\naliases: [list] # keep me\ntags: [a]\n---\n" + TEXT)

    text = edit(env, {"op": "add_tags", "tags": ["b", "a"]})

    assert text.startswith("---\naliases: [list] # keep me\n")
    assert frontmatter(text) == {"aliases": ["list"], "tags": ["a", "b"]}
    assert text.endswith("---\n" + TEXT)


def test_add_tags_to_string_tags(env: Env) -> None:
    env.kb.write(PATH, "---\ntags: a, b\n---\n" + TEXT)
    assert frontmatter(edit(env, {"op": "add_tags", "tags": ["c"]})) == {"tags": ["a", "b", "c"]}


def test_remove_tags_to_empty_drops_block(env: Env) -> None:
    env.kb.write(PATH, "---\ntags: [shopping, Home]\n---\n" + TEXT)
    assert edit(env, {"op": "remove_tags", "tags": ["home", "shopping"]}) == TEXT


def test_remove_tags_keeps_other_keys(env: Env) -> None:
    env.kb.write(PATH, "---\ntitle: x\ntags: [a, b]\n---\n" + TEXT)

    text = edit(env, {"op": "remove_tags", "tags": ["a"]})

    assert frontmatter(text) == {"title": "x", "tags": ["b"]}
    text = edit(env, {"op": "remove_tags", "tags": ["b"]})
    assert frontmatter(text) == {"title": "x"}


def test_remove_missing_tag_is_a_no_op(note: Env) -> None:
    assert edit(note, {"op": "remove_tags", "tags": ["nope"]}) == TEXT


def test_malformed_frontmatter_fails_tag_edit(env: Env) -> None:
    env.kb.write(PATH, "---\ntags: [a\n---\n" + TEXT)
    with pytest.raises(ValueError, match=r"edit 1 \(add_tags\): .*frontmatter"):
        edit(env, {"op": "add_tags", "tags": ["b"]})


def test_edits_apply_in_order(note: Env) -> None:
    text = edit(
        note,
        {"op": "replace", "old_text": "- milk", "new_text": "- oat milk"},
        {"op": "replace", "old_text": "oat milk", "new_text": "soy milk"},
        {"op": "append", "text": "- tea"},
    )
    assert text == "# Shopping\n\n- soy milk\n- bread\n\n- tea\n"


def test_one_failure_writes_nothing(note: Env) -> None:
    before = note.kb.touched_paths()
    with pytest.raises(ValueError, match=r"edit 2 \(replace\)"):
        edit(
            note,
            {"op": "append", "text": "- tea"},
            {"op": "replace", "old_text": "- eggs", "new_text": "x"},
        )
    assert note.kb.read(PATH) == TEXT
    assert note.kb.touched_paths() == before


def test_missing_note(env: Env) -> None:
    with pytest.raises(FileNotFoundError):
        edit(env, {"op": "append", "text": "x"})


@pytest.mark.parametrize(
    "path",
    ["personal/diary.md", "notes", "notes/x.txt", "notes/../personal/d.md", "/notes/x.md", ""],
)
def test_only_notes_under_kb_notes(path: str) -> None:
    with pytest.raises(ValidationError, match="KB/notes/"):
        EditNoteInputs.model_validate({"path": path, "edits": [{"op": "append", "text": "x"}]})


@pytest.mark.parametrize(
    "edit_",
    [
        {"op": "replace", "old_text": "", "new_text": "x"},
        {"op": "replace", "old_text": "a"},
        {"op": "replace", "old_text": "a", "new_text": "b", "text": "c"},
        {"op": "append"},
        {"op": "append", "text": "  "},
        {"op": "add_tags", "tags": []},
        {"op": "add_tags", "tags": ["a.b"]},
        {"op": "remove_tags", "text": "x"},
        {"op": "delete"},
    ],
)
def test_each_op_needs_exactly_its_fields(edit_: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        EditNoteInputs.model_validate({"path": PATH, "edits": [edit_]})


def test_edit_count_limits() -> None:
    append = {"op": "append", "text": "x"}
    with pytest.raises(ValidationError):
        EditNoteInputs.model_validate({"path": PATH, "edits": []})
    with pytest.raises(ValidationError):
        EditNoteInputs.model_validate({"path": PATH, "edits": [append] * 21})


def test_identity_preview_and_schema(env: Env) -> None:
    skill = EditNote()
    inputs = EditNoteInputs.model_validate({"path": PATH, "edits": [{"op": "append", "text": "x"}]})
    schema = EditNoteInputs.model_json_schema()

    assert skill.name == "notes.edit_note"
    assert skill.risk == "write"
    assert skill.inputs is EditNoteInputs
    assert skill.preview(inputs, env.out).outputs == ["KB/notes/list.md"]
    assert "kb_read" in schema["properties"]["path"]["description"]
    assert "exactly once" in str(schema)


@pytest.mark.parametrize(
    ("text", "why"),
    [("---\ntags: [a]\n" + TEXT, "no closing"), ("---\n- a list\n---\n" + TEXT, "not a mapping")],
)
def test_unreadable_frontmatter_fails_tag_edit(env: Env, text: str, why: str) -> None:
    env.kb.write(PATH, text)
    with pytest.raises(ValueError, match=why):
        edit(env, {"op": "remove_tags", "tags": ["a"]})
    assert env.kb.read(PATH) == text


def test_owner_tags_that_are_not_valid_are_kept(env: Env) -> None:
    env.kb.write(PATH, "---\ntags: ['2026', a]\n---\n" + TEXT)
    assert frontmatter(edit(env, {"op": "remove_tags", "tags": ["a"]})) == {"tags": ["2026"]}
