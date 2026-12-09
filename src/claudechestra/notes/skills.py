"""``notes.write_note``: create a new note at ``KB/notes/<title>.md``, never overwrite one.

Optional tags go into a YAML ``tags:`` list in the note's frontmatter."""

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

from claudechestra.interfaces import SkillContext
from claudechestra.models import Risk, SkillResult, StepPreview

FOLDER = "notes"
FORBIDDEN = re.compile(r'[/\\:*?"<>|#^\[\]\x00-\x08\x0b-\x1f\x7f]')
"""Removed from titles: path and Obsidian link characters, and control characters
other than tab, newline and carriage return, which collapse to spaces instead."""
TAG = re.compile(r"[a-z0-9_\-]+(/[a-z0-9_\-]+)*")
"""A normalized Obsidian tag: lowercase letters, digits, ``_`` and ``-``, with ``/`` nesting."""
MAX_TAGS = 10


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
    body: str = Field(
        min_length=1,
        description="The note's content, in markdown, without frontmatter.",
    )
    tags: list[str] = Field(
        default_factory=list,
        max_length=MAX_TAGS,
        description=(
            "Obsidian tags for the note, without '#'. Use the tags the task asks for; "
            "if it names none, add 1-3 short topical tags. Letters, digits, _ - and / "
            "(for nesting, e.g. project/claudechestra); no spaces."
        ),
    )

    @field_validator("title")
    @classmethod
    def _title_makes_a_filename(cls, title: str) -> str:
        if note_filename(title) == ".md":
            raise ValueError("title has no characters usable in a file name")
        return title

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, tags: list[str]) -> list[str]:
        normalized: list[str] = []
        for raw in tags:
            tag = "-".join(raw.strip().lstrip("#").split()).lower()
            if not tag or tag in normalized:
                continue
            if not TAG.fullmatch(tag) or tag.isdigit():
                raise ValueError(f"invalid tag {tag!r}: use letters, digits, _ - and / nesting")
            normalized.append(tag)
        return normalized


def render_frontmatter(tags: list[str]) -> str:
    """A YAML frontmatter block holding ``tags``; tags are already restricted to safe characters."""
    items = "".join(f"  - {tag}\n" for tag in tags)
    return f"---\ntags:\n{items}---\n"


def _has_frontmatter(body: str) -> bool:
    return body.lstrip("\ufeff").split("\n", 1)[0].rstrip() == "---"


def _kb_path(inputs: WriteNoteInputs) -> str:
    return f"{FOLDER}/{note_filename(inputs.title)}"


class WriteNote:
    name = "notes.write_note"
    description = (
        "Create a new markdown note in the knowledge base at KB/notes/<title>.md with the "
        "given body and optional tags (written as frontmatter). Fails if a note with that "
        "title already exists: it never overwrites or edits a note, writes nowhere else "
        "and runs no commands."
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
        content = inputs.body.rstrip() + "\n"
        if inputs.tags:
            if _has_frontmatter(inputs.body):
                raise ValueError("body has frontmatter; pass tags in `tags`")
            content = render_frontmatter(inputs.tags) + "\n" + content
        ctx.kb.write(path, content)
        return SkillResult(outputs=[f"KB/{path}"], message=f"Wrote KB/{path}")
