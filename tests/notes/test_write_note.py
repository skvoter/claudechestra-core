"""The built-in ``notes.write_note`` skill: new notes under ``KB/notes/``, never overwriting."""

import logging
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from claudechestra.interfaces import RunContext, SkillContext
from claudechestra.modules.loader import RawSettings
from claudechestra.notes.skills import WriteNote, WriteNoteInputs, note_filename
from claudechestra.runner.commands import CommandHelper
from claudechestra.runner.context import ScopedKnowledgeBase, StepContext
from claudechestra.runner.jail import JailedFiles, PathJail
from claudechestra.vault.kb import MarkdownKnowledgeBase
from tests.fakes import FakeRunLog


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.out = tmp_path / "out"
        self.out.mkdir()
        self.kb = MarkdownKnowledgeBase(tmp_path / "vault")
        (tmp_path / "vault" / "KB").mkdir(parents=True)
        jail = PathJail([], self.out)
        run = RunContext(run_id="r", task_id="Agent/Tasks/t.md", output_dir=self.out)
        self.ctx: SkillContext = StepContext(
            settings=RawSettings(),
            files=JailedFiles(jail),
            kb=ScopedKnowledgeBase(self.kb, "notes"),
            log=logging.Logger("test"),
            commands=CommandHelper(jail, FakeRunLog(run), time.monotonic() + 60),
        )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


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
