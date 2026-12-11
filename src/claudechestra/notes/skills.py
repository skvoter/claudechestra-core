"""The ``notes`` skills.

- ``notes.write_note``: create a new note at ``KB/notes/<title>.md``, or in a subfolder the
  task asks for (created if missing); never overwrite one. Optional tags go into a YAML
  ``tags:`` list in the note's frontmatter.
- ``notes.find_notes``: list KB notes by words and/or tags; writes nothing.
- ``notes.edit_note``: exact edits to one existing note under ``KB/notes/``; all or nothing.
- ``notes.list_tags``: count the tags used in a KB folder; writes nothing.
- ``notes.find_untagged``: list the notes of a KB folder that have no tags; writes nothing.
- ``notes.rename_tag``: rename a frontmatter tag in the listed notes under ``KB/notes/``;
  all or nothing.
"""

import re
from pathlib import Path, PurePosixPath
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from claudechestra.interfaces import SkillContext
from claudechestra.models import NoteRef, Risk, SkillResult, StepPreview
from claudechestra.notes.frontmatter import rename_tag, retag
from claudechestra.tags import normalize_tag, normalize_tags, note_tags

FOLDER = "notes"
FORBIDDEN = re.compile(r'[/\\:*?"<>|#^\[\]\x00-\x08\x0b-\x1f\x7f]')
"""Removed from titles: path and Obsidian link characters, and control characters
other than tab, newline and carriage return, which collapse to spaces instead."""
MAX_TAGS = 10
MAX_FOLDER_DEPTH = 3


def clean_name(text: str) -> str:
    """A file or folder name: unsafe characters removed, whitespace collapsed, no leading dot."""
    return " ".join(FORBIDDEN.sub("", text).split()).lstrip(".")


def note_filename(title: str) -> str:
    """The note's file name: the cleaned title with ``.md`` added."""
    return f"{clean_name(title)}.md"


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
    folder: str = Field(
        default="",
        description=(
            "Subfolder of KB/notes/ to put the note in, e.g. 'music projects' or "
            f"'projects/claudechestra' (at most {MAX_FOLDER_DEPTH} levels); created if "
            "missing. Set it only when the task explicitly asks for a folder; otherwise "
            "leave it empty and the note goes to KB/notes/. To use an existing folder, "
            "copy its name exactly from a kb_search path."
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

    @field_validator("folder")
    @classmethod
    def _clean_folder(cls, folder: str) -> str:
        return clean_folder(folder)


def clean_folder(folder: str) -> str:
    """``folder`` with each ``/``-separated part cleaned like a title; ValueError if unusable."""
    raw = [part for part in folder.split("/") if part]
    parts = [clean_name(part) for part in raw]
    if any(not part for part in parts):
        raise ValueError(f"folder has a part with no characters usable in a name: {folder!r}")
    if len(parts) > MAX_FOLDER_DEPTH:
        raise ValueError(f"folder is more than {MAX_FOLDER_DEPTH} levels deep: {folder!r}")
    if parts and parts[0].lower() in {"kb", FOLDER}:
        raise ValueError(
            f"folder is relative to KB/{FOLDER}/: give 'music projects', not "
            f"'{FOLDER}/music projects'; got {folder!r}"
        )
    return "/".join(parts)


def render_frontmatter(tags: list[str]) -> str:
    """A YAML frontmatter block holding ``tags``; tags are already restricted to safe characters."""
    items = "".join(f"  - {tag}\n" for tag in tags)
    return f"---\ntags:\n{items}---\n"


def _has_frontmatter(body: str) -> bool:
    return body.lstrip("\ufeff").split("\n", 1)[0].rstrip() == "---"


def _kb_path(inputs: WriteNoteInputs) -> str:
    return "/".join(p for p in (FOLDER, inputs.folder, note_filename(inputs.title)) if p)


def _existing_folders(ctx: SkillContext) -> set[str]:
    """KB-relative folders under ``KB/notes/`` that hold at least one note, at any depth."""
    return {
        str(parent)
        for ref in ctx.kb.list_notes(FOLDER)
        for parent in PurePosixPath(ref.path).parents
        if len(parent.parts) > 1
    }


def _check_folder_case(folder: str, existing: set[str]) -> None:
    """Fail when a level of ``folder`` exists only under another capitalisation."""
    by_lower = {path.lower(): path for path in existing}
    parts = PurePosixPath(FOLDER, folder).parts
    for depth in range(2, len(parts) + 1):
        level = "/".join(parts[:depth])
        found = by_lower.get(level.lower())
        if found is not None and found != level:
            raise ValueError(f"folder exists as 'KB/{found}/'; nothing written")


class WriteNote:
    name = "notes.write_note"
    description = (
        "Create a new markdown note in the knowledge base at KB/notes/<title>.md, or in a "
        "subfolder of KB/notes/ when the task asks for one (created if missing), with the "
        "given body and optional tags (written as frontmatter). Fails if a note with that "
        "title already exists there: it never overwrites or edits a note, writes nowhere "
        "else and runs no commands."
    )
    risk: Risk = "write"
    inputs: type[BaseModel] = WriteNoteInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, WriteNoteInputs)
        return StepPreview(outputs=[f"KB/{_kb_path(inputs)}"], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, WriteNoteInputs)
        path = _kb_path(inputs)
        new_folder = ""
        if inputs.folder:
            existing = _existing_folders(ctx)
            _check_folder_case(inputs.folder, existing)
            if f"{FOLDER}/{inputs.folder}" not in existing:
                new_folder = f" (new folder KB/{FOLDER}/{inputs.folder}/)"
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
        return SkillResult(outputs=[f"KB/{path}"], message=f"Wrote KB/{path}{new_folder}")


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
        return _check_note_path(path)


def _check_note_path(path: str) -> str:
    """``path`` if it names a note under ``KB/notes/`` (relative to ``KB/``); else ValueError."""
    parts = PurePosixPath(path).parts
    if len(parts) < 2 or parts[0] != FOLDER or ".." in parts or PurePosixPath(path).suffix != ".md":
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


# --- tag management: notes.list_tags, notes.find_untagged, notes.rename_tag ---------------------

MAX_RENAME_PATHS = 50
SCOPE_DESCRIPTION = (
    "The KB folder to look in: 'notes' (the default) for KB/notes/, another folder such as "
    "'personal', or null for all of KB/."
)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _where(scope: str | None) -> str:
    return "KB/" if scope is None else f"KB/{scope}/"


class ListTagsInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: str | None = Field(default=FOLDER, description=SCOPE_DESCRIPTION)


class ListTags:
    name = "notes.list_tags"
    description = (
        "Count the tags used in the knowledge base: every tag (frontmatter and inline #tags) "
        "with the number of notes that have it, most used first. Nested tags such as "
        "project/x are counted on their own. The list goes to the run log. Read-only."
    )
    risk: Risk = "read"
    inputs: type[BaseModel] = ListTagsInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, ListTagsInputs)
        counts: dict[str, int] = {}
        for ref in ctx.kb.list_notes(inputs.scope):
            for tag in ref.tags:
                counts[tag] = counts.get(tag, 0) + 1
        if not counts:
            return SkillResult(outputs=[], message="No tags found.")
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        lines = [f"- {tag} — {_plural(n, 'note')}" for tag, n in ranked]
        header = f"{_plural(len(ranked), 'tag')} in {_where(inputs.scope)}:"
        return SkillResult(outputs=[], message="\n".join([header, *lines]))


class FindUntaggedInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    scope: str | None = Field(default=FOLDER, description=SCOPE_DESCRIPTION)


class FindUntagged:
    name = "notes.find_untagged"
    description = (
        "List the knowledge-base notes that have no tags at all (neither frontmatter tags nor "
        "inline #tags). The list goes to the run log. Read-only."
    )
    risk: Risk = "read"
    inputs: type[BaseModel] = FindUntaggedInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        return StepPreview(outputs=[], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, FindUntaggedInputs)
        untagged = [ref for ref in ctx.kb.list_notes(inputs.scope) if not ref.tags]
        if not untagged:
            return SkillResult(outputs=[], message="Every note has tags.")
        header = f"{_plural(len(untagged), 'untagged note')} in {_where(inputs.scope)}:"
        lines = [f"- KB/{ref.path} — {ref.title}" for ref in untagged]
        return SkillResult(outputs=[], message="\n".join([header, *lines]))


class RenameTagInputs(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    old: str = Field(description="The tag to rename, without '#', e.g. 'ideas'.")
    new: str = Field(
        description="The new tag, without '#'. If a note already has it, the two are merged."
    )
    paths: list[str] = Field(
        min_length=1,
        max_length=MAX_RENAME_PATHS,
        description=(
            "Every note to change, relative to KB/, exactly as kb_search (with tags=[old]) "
            "returned them, e.g. 'notes/Todo.md'. Only notes under KB/notes/; each must have "
            "the old tag in its frontmatter."
        ),
    )

    @field_validator("old", "new")
    @classmethod
    def _normalize(cls, raw: str) -> str:
        tag = normalize_tag(raw)
        if tag is None:
            raise ValueError("tag is empty")
        return tag

    @field_validator("paths")
    @classmethod
    def _notes_once(cls, paths: list[str]) -> list[str]:
        return list(dict.fromkeys(_check_note_path(p) for p in paths))

    @model_validator(mode="after")
    def _different(self) -> Self:
        if self.old == self.new:
            raise ValueError(f"old and new are the same tag: {self.old!r}")
        return self


class RenameTag:
    name = "notes.rename_tag"
    description = (
        "Rename a tag in the frontmatter of the listed notes under KB/notes/ (or merge it into "
        "an existing tag). Find the notes first with kb_search tags=[old] and pass every "
        "path exactly. Only the exact tag changes: nested tags (old/x) and inline #tags in "
        "the text stay as they are, and the rest of each note is unchanged. If any listed "
        "note is missing or no longer has the tag, nothing is changed. Notes still carrying "
        "the old tag afterwards are named in the run log."
    )
    risk: Risk = "write"
    inputs: type[BaseModel] = RenameTagInputs

    def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
        assert isinstance(inputs, RenameTagInputs)
        return StepPreview(outputs=[f"KB/{p}" for p in inputs.paths], commands=[])

    def run(self, ctx: SkillContext, inputs: BaseModel) -> SkillResult:
        assert isinstance(inputs, RenameTagInputs)
        renamed: dict[str, str] = {}
        for path in inputs.paths:
            try:
                renamed[path] = rename_tag(ctx.kb.read(path), inputs.old, inputs.new)
            except FileNotFoundError:
                raise FileNotFoundError(f"note not found: KB/{path}; no note changed") from None
            except ValueError as e:
                raise ValueError(f"KB/{path}: {e}; no note changed") from e
        for path, text in renamed.items():
            ctx.kb.write(path, text)
        outputs = [f"KB/{p}" for p in renamed]
        lines = [
            f"Renamed tag {inputs.old!r} to {inputs.new!r} in {_plural(len(outputs), 'note')}:",
            *(f"- {o}" for o in outputs),
        ]
        inline = [f"KB/{p}" for p, text in renamed.items() if inputs.old in note_tags(text)]
        if inline:
            lines.append(f"Inline #{inputs.old} left in the text of: {', '.join(inline)}")
        left_out = [
            f"KB/{ref.path}"
            for ref in ctx.kb.list_notes(FOLDER)
            if ref.path not in renamed and inputs.old in ref.tags
        ]
        if left_out:
            lines.append(f"Not in this step, still tagged {inputs.old}: {', '.join(left_out)}")
        return SkillResult(outputs=outputs, message="\n".join(lines))
