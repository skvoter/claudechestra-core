"""``notes.write_note``: create a new note at ``KB/notes/<title>.md``, never overwrite one."""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview

FOLDER = "notes"
FORBIDDEN = re.compile(r'[/\\:*?"<>|#^\[\]\x00-\x08\x0b-\x1f\x7f]')
"""Removed from titles: path and Obsidian link characters, and control characters
other than tab, newline and carriage return, which collapse to spaces instead."""


def note_filename(title: str) -> str:
    """The note's file name: unsafe characters removed, whitespace collapsed, ``.md`` added."""
    name = " ".join(FORBIDDEN.sub("", title).split()).lstrip(".")
    return f"{name}.md"


class WriteNoteInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    title: str = Field(
        min_length=1,
        max_length=100,
        description=(
            "Title of the note; becomes the file name KB/notes/<title>.md. "
            'The characters / \\ : * ? " < > | # ^ [ ] are removed.'
        ),
    )
    body: str = Field(min_length=1, description="The note's content, in markdown.")

    @field_validator("title")
    @classmethod
    def _title_makes_a_filename(cls, title: str) -> str:
        if note_filename(title) == ".md":
            raise ValueError("title has no characters usable in a file name")
        return title


def _kb_path(inputs: WriteNoteInputs) -> str:
    return f"{FOLDER}/{note_filename(inputs.title)}"


class WriteNote:
    name = "notes.write_note"
    description = (
        "Create a new markdown note in the knowledge base at KB/notes/<title>.md with the "
        "given body. Fails if a note with that title already exists: it never overwrites or "
        "edits a note, writes nowhere else and runs no commands."
    )
    risk: Risk = "write"
    inputs: type[BaseModel] = WriteNoteInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, WriteNoteInputs)
        return StepPreview(outputs=[f"KB/{_kb_path(inputs)}"], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, WriteNoteInputs)
        path = _kb_path(inputs)
        try:
            ctx.kb.read(path)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError(f"note already exists: KB/{path}")
        ctx.kb.write(path, inputs.body.rstrip() + "\n")
        return SkillResult(outputs=[f"KB/{path}"], message=f"Wrote KB/{path}")
