"""``notes.find_notes``: list KB notes by words and/or tags; read-only."""

import pytest
from pydantic import ValidationError

from claudechestra.notes.skills import FindNotes, FindNotesInputs
from tests.notes.env import Env


def put(env: Env, path: str, text: str) -> None:
    target = env.kb_root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def notes(env: Env) -> Env:
    put(env, "notes/book.md", "---\ntags: [reading]\n---\n# Dune\n\nA desert planet.\n")
    put(env, "notes/list.md", "# Shopping\n\n#shopping milk\n")
    put(env, "personal/diary.md", "# Diary\n\n#reading on the train\n")
    return env


def run(env: Env, **inputs: object) -> str:
    result = FindNotes().run(env.ctx, FindNotesInputs.model_validate(inputs))
    assert result.outputs == []
    return result.message


def test_finds_by_tag_across_kb(notes: Env) -> None:
    assert run(notes, tags=["#Reading"]) == (
        "2 notes found:\n"
        "- KB/notes/book.md — Dune [reading]\n"
        "- KB/personal/diary.md — Diary [reading]"
    )


def test_finds_by_title_and_content(notes: Env) -> None:
    assert run(notes, query="shopping") == "1 note found:\n- KB/notes/list.md — Shopping [shopping]"
    assert "KB/notes/book.md — Dune" in run(notes, query="desert")


def test_scope_limits_folder(notes: Env) -> None:
    assert "personal" not in run(notes, tags=["reading"], scope="notes")


def test_nothing_found(notes: Env) -> None:
    assert run(notes, query="zebra") == "No notes found."


def test_writes_nothing(notes: Env) -> None:
    run(notes, query="dune")
    assert notes.kb.touched_paths() == []


@pytest.mark.parametrize(
    "data",
    [{}, {"query": "  "}, {"tags": ["#"]}, {"tags": ["a.b"]}, {"query": "x", "extra": 1}],
)
def test_needs_query_or_valid_tags(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        FindNotesInputs.model_validate(data)


def test_identity_and_preview(env: Env) -> None:
    skill = FindNotes()
    preview = skill.preview(FindNotesInputs(query="x"), env.out)

    assert skill.name == "notes.find_notes"
    assert skill.risk == "read"
    assert skill.inputs is FindNotesInputs
    assert (preview.outputs, preview.commands) == ([], [])
