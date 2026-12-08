"""Task note parsing and lossless editing. Pure functions on note text, no I/O.

The agent only changes ``status``, ``run_id``, ``plan_sha`` and the ``## Plan`` / ``## Result``
sections; every other byte of the note is kept as the owner wrote it, line endings included.
"""

import re
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any, Literal

from pydantic import ValidationError
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from claudechestra.models import Task, TaskStatus

PLAN_START = "<!-- plan:start -->"
"""Opens the agent's plan inside ``## Plan``; text outside the markers is owner feedback."""
PLAN_END = "<!-- plan:end -->"

SectionName = Literal["Plan", "Result"]


class NoteFormatError(ValueError):
    """The note cannot be read: no frontmatter, bad YAML or invalid task fields."""


_OPEN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_CLOSE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_HEADING = re.compile(r"^(#{1,2})[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
_SAFE_VALUE = re.compile(r"[A-Za-z0-9._:-]+")
_PLAN_BLOCK = re.compile(rf"{re.escape(PLAN_START)}.*?(?:{re.escape(PLAN_END)}|\Z)", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.S)


# --- public API ---------------------------------------------------------------------------


def has_frontmatter(text: str) -> bool:
    """True when the note opens with a ``---`` line (a BOM before it is allowed)."""
    first = _split_lines(text)[:1]
    return bool(first) and _bare(first[0]).removeprefix("\ufeff").rstrip() == "---"


def add_frontmatter(text: str, *, created: datetime) -> str:
    """Turn a plain note (no frontmatter) into a ``new`` task note created at ``created``.

    ``created`` is written as local wall time to the minute (the template's format). The owner's
    text follows unchanged, except that a leading BOM is dropped; line endings are kept.
    """
    if has_frontmatter(text):
        raise ValueError("note already has frontmatter")
    nl = _newline(text)
    stamp = created.astimezone().strftime("%Y-%m-%dT%H:%M")
    block = nl.join(["---", "status: new", f"created: {stamp}", "---", ""])
    return block + text.removeprefix("\ufeff")


def parse_note(task_id: str, text: str) -> Task:
    """Read a task note; ``task_id`` is its vault-relative path."""
    lines, close = _frontmatter_bounds(text)
    data = _load_frontmatter(lines, close)
    headings = _headings(lines, close + 1)

    title_at = next((i for i, level, _ in headings if level == 1), None)
    if title_at is None:
        title = PurePosixPath(task_id).stem
        body_start = close + 1
    else:
        title = next(name for i, _, name in headings if i == title_at)
        body_start = title_at + 1
    body_end = next(
        (i for i, level, name in headings if i >= body_start and _is_section(level, name)),
        len(lines),
    )

    status = data.get("status")
    owner_comment = None
    if status == TaskStatus.NEW.value:
        owner_comment = _owner_comment(read_section(text, "Plan"))

    inputs = data.get("inputs")
    try:
        return Task(
            id=task_id,
            title=title,
            body=_clean("".join(lines[body_start:body_end])),
            status=status,
            created=data.get("created"),
            skill_hint=_optional_str(data.get("skill_hint")),
            inputs=[str(x) for x in inputs] if isinstance(inputs, list) else inputs or [],
            run_id=_optional_str(data.get("run_id")),
            plan_sha=_optional_str(data.get("plan_sha")),
            owner_comment=owner_comment,
        )
    except ValidationError as e:
        raise NoteFormatError(f"invalid task fields: {e}") from e


def set_fields(
    text: str,
    *,
    status: TaskStatus | None = None,
    run_id: str | None = None,
    plan_sha: str | None = None,
) -> str:
    """Set the given frontmatter fields (``None`` = unchanged); every other line is kept."""
    updates = {
        key: value
        for key, value in (
            ("status", status.value if status is not None else None),
            ("run_id", run_id),
            ("plan_sha", plan_sha),
        )
        if value is not None
    }
    if not updates:
        return text
    for key, value in updates.items():
        if not _SAFE_VALUE.fullmatch(value):
            raise ValueError(f"{key} may only contain letters, digits and . _ : -: {value!r}")

    lines, close = _frontmatter_bounds(text)
    data = _load_frontmatter(lines, close)
    nl = _newline(text)
    added: list[str] = []
    for key, value in updates.items():
        rendered = _scalar(value)
        if key not in data:
            added.append(f"{key}: {rendered}{nl}")
            continue
        at = data.lc.key(key)[0] + 1  # +1: the opening "---" line
        lines[at] = _replace_value(lines[at], key, rendered)
    return "".join(lines[:close] + added + lines[close:])


def read_section(text: str, name: SectionName) -> str | None:
    """Return the text under ``## <name>`` as written, or ``None`` if there is no such section."""
    lines, close = _frontmatter_bounds(text)
    span = _section_span(lines, close, name)
    if span is None:
        return None
    start, end = span
    return "".join(lines[start + 1 : end])


def replace_section(text: str, name: SectionName, content: str) -> str:
    """Replace the body of ``## <name>``, or add the section if missing; the rest is kept."""
    if _headings(_split_lines(content), 0):
        raise ValueError("section content must not contain level 1 or 2 headings")
    lines, close = _frontmatter_bounds(text)
    nl = _newline(text)
    stripped = content.replace("\r\n", "\n").strip("\n")
    new = [line + nl for line in stripped.split("\n")] if stripped else []

    span = _section_span(lines, close, name)
    if span is not None:
        start, end = span
        heading = lines[start] if lines[start].endswith("\n") else lines[start] + nl
        gap = [nl] if end < len(lines) else []
        return "".join([*lines[:start], heading, *new, *gap, *lines[end:]])

    heading = f"## {name}{nl}"
    result = _section_span(lines, close, "Result") if name == "Plan" else None
    if result is not None:
        at = result[0]
        return "".join([*lines[:at], heading, *new, nl, *lines[at:]])
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    return "".join([*lines, nl, heading, *new])


# --- lines and frontmatter ----------------------------------------------------------------


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _split_lines(text: str) -> list[str]:
    """Split on ``\\n`` only, keeping line endings (``str.splitlines`` also splits on others)."""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _bare(line: str) -> str:
    return line.rstrip("\r\n")


def _frontmatter_bounds(text: str) -> tuple[list[str], int]:
    """Return the note's lines and the index of the closing frontmatter delimiter."""
    if not has_frontmatter(text):
        raise NoteFormatError("note has no frontmatter")
    lines = _split_lines(text)
    for i in range(1, len(lines)):
        if _bare(lines[i]).rstrip() in ("---", "..."):
            return lines, i
    raise NoteFormatError("frontmatter is not closed")


def _load_frontmatter(lines: list[str], close: int) -> CommentedMap:
    try:
        data = YAML(typ="rt").load("".join(lines[1:close]))
    except YAMLError as e:
        raise NoteFormatError(f"frontmatter is not valid YAML: {e}") from e
    if not isinstance(data, CommentedMap):
        raise NoteFormatError("frontmatter is not a mapping")
    return data


def _scalar(value: str) -> str:
    """Write ``value`` plain if YAML reads it back as the same string, else double-quoted."""
    return value if YAML(typ="safe").load(value) == value else f'"{value}"'


def _replace_value(line: str, key: str, rendered: str) -> str:
    """Swap the value on a ``key: value  # comment`` line, keeping spacing and comment."""
    field = re.compile(
        rf"^(?P<key>{re.escape(key)}:[ \t]*)"
        r"(?P<value>\"[^\"]*\"|'[^']*'|[^#\r\n]*?)"
        r"(?P<rest>[ \t]*(?:#.*)?\r?\n?)$"
    )
    m = field.match(line)
    if m is None:
        raise NoteFormatError(f"cannot edit {key!r} on line: {line!r}")
    prefix = m["key"] if m["key"][-1] in " \t" else m["key"] + " "
    return prefix + rendered + m["rest"]


# --- headings and sections ----------------------------------------------------------------


def _headings(lines: list[str], start: int) -> list[tuple[int, int, str]]:
    """Level 1 and 2 headings outside fenced code blocks, as (line index, level, text)."""
    found: list[tuple[int, int, str]] = []
    fence: str | None = None
    for i in range(start, len(lines)):
        line = _bare(lines[i])
        if fence is not None:
            m = _CLOSE_FENCE.match(line)
            if m and m[1][0] == fence[0] and len(m[1]) >= len(fence):
                fence = None
            continue
        if m := _OPEN_FENCE.match(line):
            fence = m[1]
        elif m := _HEADING.match(line):
            found.append((i, len(m[1]), m[2]))
    return found


def _is_section(level: int, name: str) -> bool:
    return level == 2 and name in ("Plan", "Result")


def _section_span(lines: list[str], close: int, name: SectionName) -> tuple[int, int] | None:
    """(heading line, end line) of the first ``## <name>``; the end is exclusive."""
    headings = _headings(lines, close + 1)
    for n, (i, level, text) in enumerate(headings):
        if level == 2 and text == name:
            end = headings[n + 1][0] if n + 1 < len(headings) else len(lines)
            return i, end
    return None


# --- field helpers ------------------------------------------------------------------------


def _clean(text: str) -> str:
    return text.replace("\r\n", "\n").strip()


def _optional_str(value: Any) -> str | None:
    return None if value is None or value == "" else str(value)


def _owner_comment(plan: str | None) -> str | None:
    if plan is None:
        return None
    feedback = _clean(_HTML_COMMENT.sub("", _PLAN_BLOCK.sub("", plan)))
    return feedback or None
