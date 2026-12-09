"""The ``notes`` skills.

- ``notes.write_note``: create a new note at ``KB/notes/<title>.md``, never overwrite one.
  Optional tags go into a YAML ``tags:`` list in the note's frontmatter.
- ``notes.find_notes``: list KB notes by words and/or tags; writes nothing.
- ``notes.edit_note``: exact edits to one existing note under ``KB/notes/``; all or nothing.
"""

import re
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from claudechestra.interfaces import SkillContext
from claudechestra.models import NoteRef, Risk, SkillResult, StepPreview
from claudechestra.notes.frontmatter import retag
from claudechestra.tags import normalize_tags

FOLDER = "notes"
FORBIDDEN = re.compile(r'[/\\:*?"<>|#^\[\]\x00-\x08\x0b-\x1f\x7f]')
"""Removed from titles: path and Obsidian link characters, and control characters
other than tab, newline and carriage return, which collapse to spaces instead."""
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
        return normalize_tags(tags)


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


# --- notes.find_notes ---------------------------------------------------------------------------


class FindNotesInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str = Field(default="", description="Words that must all be in the title or text.")
    tags: list[str] = Field(
        default_factory=list,
        max_length=MAX_TAGS,
        description="Tags the notes must all have, without '#'; 'project' also finds 'project/x'.",
    )
    scope: str | None = Field(
        default=None, description="A KB folder to look in, e.g. 'notes'. Omit for all of KB."
    )

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, tags: list[str]) -> list[str]:
        return normalize_tags(tags)

    @model_validator(mode="after")
    def _query_or_tags(self) -> Self:
        if not self.query.strip() and not self.tags:
            raise ValueError("give a query or tags")
        return self


def _hit_line(ref: NoteRef) -> str:
    tags = f" [{', '.join(ref.tags)}]" if ref.tags else ""
    return f"- KB/{ref.path} — {ref.title}{tags}"


class FindNotes:
    name = "notes.find_notes"
    description = (
        "List knowledge-base notes (anywhere in KB/) whose title or text contains all the "
        "query words and/or that have all the given tags. The list goes to the run log. "
        "Read-only: use it when the task asks which notes exist, not to prepare an edit "
        "(look notes up with kb_search for that)."
    )
    risk: Risk = "read"
    inputs: type[BaseModel] = FindNotesInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, FindNotesInputs)
        hits = ctx.kb.search(inputs.query, inputs.scope, inputs.tags)
        if not hits:
            return SkillResult(outputs=[], message="No notes found.")
        header = f"{len(hits)} note{'' if len(hits) == 1 else 's'} found:"
        return SkillResult(outputs=[], message="\n".join([header, *map(_hit_line, hits)]))


# --- notes.edit_note ----------------------------------------------------------------------------

EditOp = Literal["replace", "append", "add_tags", "remove_tags"]
_EDIT_FIELDS: dict[str, set[str]] = {
    "replace": {"old_text", "new_text"},
    "append": {"text"},
    "add_tags": {"tags"},
    "remove_tags": {"tags"},
}
MAX_EDITS = 20


class Edit(BaseModel):
    """One change to a note; ``op`` decides which other fields it takes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: EditOp = Field(
        description=(
            "replace: swap old_text for new_text. append: add text at the end. "
            "add_tags / remove_tags: change the frontmatter tags."
        )
    )
    old_text: str | None = Field(
        default=None,
        description=(
            "replace only: the text to replace, copied exactly from kb_read; it must occur "
            "exactly once in the note (include enough context to make it unique)."
        ),
    )
    new_text: str | None = Field(
        default=None, description="replace only: the replacement text (may be empty)."
    )
    text: str | None = Field(default=None, description="append only: markdown to add at the end.")
    tags: list[str] | None = Field(
        default=None, max_length=MAX_TAGS, description="add_tags / remove_tags only, without '#'."
    )

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, tags: list[str] | None) -> list[str] | None:
        return None if tags is None else normalize_tags(tags)

    @model_validator(mode="after")
    def _fields_match_op(self) -> Self:
        given = {
            f for f in ("old_text", "new_text", "text", "tags") if getattr(self, f) is not None
        }
        needed = _EDIT_FIELDS[self.op]
        if given != needed:
            raise ValueError(f"{self.op} takes exactly: {', '.join(sorted(needed))}")
        if self.op == "replace" and not self.old_text:
            raise ValueError("replace needs a non-empty old_text")
        if self.op == "append" and not (self.text or "").strip():
            raise ValueError("append needs non-empty text")
        if self.tags is not None and not self.tags:
            raise ValueError(f"{self.op} needs at least one tag")
        return self


class EditNoteInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str = Field(
        description=(
            "The note's path relative to KB/, exactly as kb_search returned it and kb_read "
            "showed it, e.g. 'notes/Shopping list.md'. Only notes under KB/notes/ can be edited."
        )
    )
    edits: list[Edit] = Field(
        min_length=1,
        max_length=MAX_EDITS,
        description="The changes, applied in order. If any fails, the note is left unchanged.",
    )

    @field_validator("path")
    @classmethod
    def _under_notes(cls, path: str) -> str:
        parts = PurePosixPath(path).parts
        if (
            len(parts) < 2
            or parts[0] != FOLDER
            or ".." in parts
            or PurePosixPath(path).suffix != ".md"
        ):
            raise ValueError(
                f"only notes under KB/{FOLDER}/ can be edited: give a path like "
                f"'{FOLDER}/<name>.md', got {path!r}"
            )
        return path


def apply_edit(text: str, edit: Edit) -> str:
    """``text`` with one edit applied; ``ValueError`` says why it cannot be."""
    match edit.op:
        case "replace":
            assert edit.old_text is not None
            assert edit.new_text is not None
            count = text.count(edit.old_text)
            if count == 0:
                raise ValueError("old_text not found in the note")
            if count > 1:
                raise ValueError(f"old_text found {count} times; it must occur exactly once")
            return text.replace(edit.old_text, edit.new_text)
        case "append":
            assert edit.text is not None
            base = text if not text or text.endswith("\n") else text + "\n"
            return f"{base}\n{edit.text.rstrip()}\n"
        case "add_tags":
            return retag(text, add=edit.tags or [])
        case "remove_tags":
            return retag(text, remove=edit.tags or [])


class EditNote:
    name = "notes.edit_note"
    description = (
        "Edit one existing note under KB/notes/: replace exact text, append text, or add or "
        "remove frontmatter tags. Look the note up with kb_search and kb_read first and use "
        "its exact path and text. The edits apply in order; if any fails (for example the "
        "text to replace is no longer there), the note is left unchanged. It creates, "
        "renames and deletes no notes and runs no commands."
    )
    risk: Risk = "write"
    inputs: type[BaseModel] = EditNoteInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, EditNoteInputs)
        return StepPreview(outputs=[f"KB/{inputs.path}"], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, EditNoteInputs)
        original = ctx.kb.read(inputs.path)
        text = original
        for n, edit in enumerate(inputs.edits, 1):
            try:
                text = apply_edit(text, edit)
            except ValueError as e:
                raise ValueError(f"edit {n} ({edit.op}): {e}; KB/{inputs.path} unchanged") from e
        if text != original:
            ctx.kb.write(inputs.path, text)
        changed = "Edited" if text != original else "No change to"
        return SkillResult(outputs=[f"KB/{inputs.path}"], message=f"{changed} KB/{inputs.path}")
