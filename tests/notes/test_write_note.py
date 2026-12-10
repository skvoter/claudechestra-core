"""The built-in ``notes.write_note`` skill: new notes under ``KB/notes/``, never overwriting."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError
from ruamel.yaml import YAML

from claudechestra.notes.skills import (
    WriteNote,
    WriteNoteInputs,
    clean_name,
    note_filename,
    render_frontmatter,
)
from tests.notes.env import Env


def inputs(title: str = "Shopping list", body: str = "- milk\n") -> WriteNoteInputs:
    return WriteNoteInputs(title=title, body=body)


def test_writes_note_under_kb_notes(env: Env) -> None:
    result = WriteNote().run(env.ctx, inputs(body="- milk\n\n\n"))

    assert env.kb.read("notes/Shopping list.md") == "- milk\n"
    assert env.kb.touched_paths() == ["KB/notes/Shopping list.md"]
    assert result.outputs == ["KB/notes/Shopping list.md"]
    assert result.message == "Wrote KB/notes/Shopping list.md"
    assert list(env.out.iterdir()) == []


@pytest.mark.parametrize(
    ("title", "filename"),
    [
        ("a/b:c?", "abc.md"),
        ('*"<>|#^[]\\x', "x.md"),
        ("  Two   words ", "Two words.md"),
        ("..hidden", "hidden.md"),
        ("Tab\there", "Tab here.md"),
        ("line\x00break\x7f", "linebreak.md"),
        ("Mixed Case", "Mixed Case.md"),
    ],
)
def test_note_filename(title: str, filename: str) -> None:
    assert note_filename(title) == filename
    assert clean_name(title) + ".md" == filename


@pytest.mark.parametrize(
    "data",
    [
        {"title": "", "body": "x"},
        {"title": "t" * 101, "body": "x"},
        {"title": "///", "body": "x"},
        {"title": " . ", "body": "x"},
        {"title": "ok", "body": ""},
        {"title": "ok", "body": "x", "path": "elsewhere.md"},
    ],
)
def test_invalid_inputs_rejected(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        WriteNoteInputs.model_validate(data)


def test_existing_note_is_not_overwritten(env: Env) -> None:
    env.kb.write("notes/Keep.md", "owner\n")
    before = env.kb.touched_paths()

    with pytest.raises(FileExistsError, match=r"KB/notes/Keep\.md"):
        WriteNote().run(env.ctx, inputs(title="Keep"))

    assert env.kb.read("notes/Keep.md") == "owner\n"
    assert env.kb.touched_paths() == before


def test_preview_matches_run(env: Env) -> None:
    skill = WriteNote()
    preview = skill.preview(inputs(), env.out)

    assert preview.commands == []
    assert preview.outputs == skill.run(env.ctx, inputs()).outputs


def test_skill_identity() -> None:
    skill = WriteNote()

    assert skill.name == "notes.write_note"
    assert skill.risk == "write"
    assert skill.inputs is WriteNoteInputs
    assert "KB/notes/" in skill.description


def tagged(tags: list[str], body: str = "- milk\n") -> WriteNoteInputs:
    return WriteNoteInputs(title="Shopping list", body=body, tags=tags)


def test_tags_default_to_none() -> None:
    assert inputs().tags == []


@pytest.mark.parametrize(
    ("given", "normalized"),
    [
        (["#Reading", " deep  work ", "reading"], ["reading", "deep-work"]),
        (["Project/Claudechestra"], ["project/claudechestra"]),
        (["a_b-c", "2026x"], ["a_b-c", "2026x"]),
        (["#", "  ", "ok"], ["ok"]),
    ],
)
def test_tags_are_normalized(given: list[str], normalized: list[str]) -> None:
    assert tagged(given).tags == normalized


@pytest.mark.parametrize("tag", ["123", "a/", "/a", "a//b", "a,b", "a.b", "naïve!", "#x#y"])
def test_bad_tags_rejected_by_name(tag: str) -> None:
    with pytest.raises(ValidationError, match=re.escape(tag.lstrip("#").lower())):
        tagged([tag])


def test_at_most_ten_tags() -> None:
    tagged([f"t{i}" for i in range(10)])
    with pytest.raises(ValidationError):
        tagged([f"t{i}" for i in range(11)])


def test_schema_tells_the_planner_about_tags() -> None:
    tags = WriteNoteInputs.model_json_schema()["properties"]["tags"]

    assert tags["type"] == "array"
    assert "without '#'" in tags["description"]
    assert "1-3" in tags["description"]


def test_render_frontmatter_parses_back() -> None:
    text = render_frontmatter(["reading", "project/claudechestra"])

    assert text == "---\ntags:\n  - reading\n  - project/claudechestra\n---\n"
    assert YAML(typ="safe").load(text.split("---")[1]) == {
        "tags": ["reading", "project/claudechestra"]
    }


def test_tags_written_as_frontmatter(env: Env) -> None:
    WriteNote().run(env.ctx, tagged(["a", "b"], body="- milk\n\n"))

    assert env.kb.read("notes/Shopping list.md") == ("---\ntags:\n  - a\n  - b\n---\n\n- milk\n")


def test_no_tags_output_unchanged(env: Env) -> None:
    WriteNote().run(env.ctx, tagged([]))

    assert env.kb.read("notes/Shopping list.md") == "- milk\n"


def test_body_frontmatter_with_tags_fails_and_writes_nothing(env: Env) -> None:
    body = "---\naliases: [x]\n---\n\ntext\n"

    with pytest.raises(ValueError, match="pass tags in `tags`"):
        WriteNote().run(env.ctx, tagged(["a"], body=body))

    assert env.kb.touched_paths() == []
    with pytest.raises(FileNotFoundError):
        env.kb.read("notes/Shopping list.md")


def test_body_frontmatter_without_tags_written_unchanged(env: Env) -> None:
    body = "---\naliases: [x]\n---\n\ntext\n"
    WriteNote().run(env.ctx, tagged([], body=body))

    assert env.kb.read("notes/Shopping list.md") == body


def test_tagged_note_never_overwrites(env: Env) -> None:
    env.kb.write("notes/Shopping list.md", "owner\n")

    with pytest.raises(FileExistsError):
        WriteNote().run(env.ctx, tagged(["a"]))

    assert env.kb.read("notes/Shopping list.md") == "owner\n"


# --- folder: subfolders of KB/notes/ (task 040) ------------------------------------------------


def in_folder(folder: str, title: str = "T", tags: list[str] | None = None) -> WriteNoteInputs:
    return WriteNoteInputs(title=title, body="x\n", folder=folder, tags=tags or [])


def tree(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text() if p.is_file() else "<dir>"
        for p in sorted(root.rglob("*"))
    }


def test_folder_defaults_to_none() -> None:
    assert inputs().folder == ""


@pytest.mark.parametrize(
    ("given", "cleaned"),
    [
        ("music projects", "music projects"),
        ("a/b/c", "a/b/c"),
        ("/a//b/", "a/b"),
        ("a:b", "ab"),
        (".hidden", "hidden"),
        ("  x  ", "x"),
        ("Projects/Claudechestra", "Projects/Claudechestra"),
        ("", ""),
        ("/", ""),
    ],
)
def test_folder_is_cleaned(given: str, cleaned: str) -> None:
    assert in_folder(given).folder == cleaned


@pytest.mark.parametrize("folder", ["a/b/c/d", "..", ".", "a/../b", "a/*?/b", " . "])
def test_bad_folder_rejected(folder: str) -> None:
    with pytest.raises(ValidationError):
        in_folder(folder)


@pytest.mark.parametrize("folder", ["notes/x", "Notes/x", "KB/x", "kb", "notes"])
def test_folder_repeating_the_base_path_rejected(folder: str) -> None:
    with pytest.raises(ValidationError, match="relative to KB/notes/"):
        in_folder(folder)


def test_schema_tells_the_planner_when_to_use_folder() -> None:
    folder = WriteNoteInputs.model_json_schema()["properties"]["folder"]

    assert "only when" in folder["description"].lower()
    assert "KB/notes/" in folder["description"]


def test_skill_mentions_subfolders() -> None:
    assert "subfolder" in WriteNote().description


def test_missing_folder_is_created(env: Env) -> None:
    result = WriteNote().run(env.ctx, in_folder("music projects", "Mixtape"))

    assert env.kb.read("notes/music projects/Mixtape.md") == "x\n"
    assert env.kb.touched_paths() == ["KB/notes/music projects/Mixtape.md"]
    assert result.outputs == ["KB/notes/music projects/Mixtape.md"]
    assert result.message == (
        "Wrote KB/notes/music projects/Mixtape.md (new folder KB/notes/music projects/)"
    )


def test_existing_folder_is_reused(env: Env) -> None:
    env.kb.write("notes/music projects/Old.md", "old\n")

    result = WriteNote().run(env.ctx, in_folder("music projects", "New"))

    assert env.kb.read("notes/music projects/New.md") == "x\n"
    assert result.message == "Wrote KB/notes/music projects/New.md"


def test_nested_folder_new_below_existing(env: Env) -> None:
    env.kb.write("notes/a/Old.md", "old\n")

    result = WriteNote().run(env.ctx, in_folder("a/b"))

    assert env.kb.read("notes/a/b/T.md") == "x\n"
    assert result.message.endswith("(new folder KB/notes/a/b/)")


def test_existing_note_in_folder_is_not_overwritten(env: Env) -> None:
    env.kb.write("notes/f/T.md", "owner\n")
    before = env.kb.touched_paths()

    with pytest.raises(FileExistsError, match=r"KB/notes/f/T\.md"):
        WriteNote().run(env.ctx, in_folder("f"))

    assert env.kb.read("notes/f/T.md") == "owner\n"
    assert env.kb.touched_paths() == before


@pytest.mark.parametrize(
    ("existing", "folder", "named"),
    [
        ("notes/music projects/Old.md", "Music Projects", "KB/notes/music projects/"),
        ("notes/a/sub/Old.md", "a/Sub", "KB/notes/a/sub/"),
        ("notes/A/Old.md", "a/new", "KB/notes/A/"),
    ],
)
def test_case_only_folder_clash_fails_and_writes_nothing(
    env: Env, existing: str, folder: str, named: str
) -> None:
    env.kb.write(existing, "old\n")
    before, touched = tree(env.kb_root), env.kb.touched_paths()

    with pytest.raises(ValueError, match=f"folder exists as '{re.escape(named)}'"):
        WriteNote().run(env.ctx, in_folder(folder))

    assert tree(env.kb_root) == before
    assert env.kb.touched_paths() == touched


def test_same_title_in_two_folders(env: Env) -> None:
    WriteNote().run(env.ctx, in_folder("a"))
    WriteNote().run(env.ctx, in_folder("b"))

    assert env.kb.touched_paths() == ["KB/notes/a/T.md", "KB/notes/b/T.md"]


def test_tags_with_folder(env: Env) -> None:
    WriteNote().run(env.ctx, in_folder("f", tags=["music"]))

    assert env.kb.read("notes/f/T.md") == "---\ntags:\n  - music\n---\n\nx\n"


def test_preview_matches_run_with_folder(env: Env) -> None:
    skill = WriteNote()
    given = in_folder("music projects/2026", "Mixtape")

    preview = skill.preview(given, env.out)

    assert preview.outputs == ["KB/notes/music projects/2026/Mixtape.md"]
    assert preview.outputs == skill.run(env.ctx, given).outputs
