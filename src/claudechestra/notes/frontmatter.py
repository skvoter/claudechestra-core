"""Changing a note's frontmatter ``tags`` without touching anything else. Pure, no I/O.

The YAML is round-tripped with ``ruamel.yaml``, so other keys, their order, quoting and
comments stay as they were; the body after the block is never re-encoded.
"""

import io
import re
from collections.abc import Sequence
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from claudechestra.tags import normalize_tag


def retag(text: str, *, add: Sequence[str] = (), remove: Sequence[str] = ()) -> str:
    """``text`` with normalized ``add`` tags added and ``remove`` tags removed.

    Existing tags keep their spelling and compare normalized. A missing block is created;
    a ``tags`` key left empty is dropped, and so is a block left with no keys. A note whose
    tags do not change is returned as is. Unreadable frontmatter raises ``ValueError``.
    """
    block, body = _split(text)
    data = _load(block)
    current = _tags_of(data.get("tags"))
    keys = [_key(t) for t in current]
    kept = [t for t, k in zip(current, keys, strict=True) if k not in set(remove)]
    added = [t for t in dict.fromkeys(add) if t not in keys]
    tags = kept + added
    if tags == current:
        return text
    if tags:
        data["tags"] = tags
    else:
        data.pop("tags", None)
    if not data:
        return body
    return f"---\n{_dump(data)}---\n{body}"


def rename_tag(text: str, old: str, new: str) -> str:
    """``text`` with frontmatter tag ``old`` renamed to ``new`` (both normalized), in place.

    Only exact matches change (nested tags are other tags); the other tags keep their order
    and spelling. If ``new`` is already there, ``old`` is dropped instead (a merge). The body
    is never touched. A note without ``old`` in its frontmatter raises ``ValueError``.
    """
    block, body = _split(text)
    data = _load(block)
    value = data.get("tags")
    tags: list[Any] = value if isinstance(value, list) else _tags_of(value)
    keys = [None if t is None else _key(str(t)) for t in tags]
    if old not in keys:
        raise ValueError(f"no frontmatter tag {old!r}")
    kept_new = new in keys
    for i, key in enumerate(keys):
        if key == old and not kept_new:
            tags[i] = new
            kept_new = True
    for i in reversed(range(len(keys))):
        if keys[i] == old and tags[i] != new:
            del tags[i]
    data["tags"] = tags
    return f"---\n{_dump(data)}---\n{body}"


def _split(text: str) -> tuple[str, str]:
    """The frontmatter block (without the ``---`` lines) and the body after it."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return "", text
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "".join(lines[1:i]), "".join(lines[i + 1 :])
    raise ValueError("cannot read the note's frontmatter: no closing '---'")


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def _load(block: str) -> Any:
    if not block.strip():
        return CommentedMap()
    try:
        data = _yaml().load(block)
    except YAMLError as e:
        raise ValueError(f"cannot read the note's frontmatter: {e}") from e
    if not isinstance(data, dict):
        raise ValueError("cannot read the note's frontmatter: it is not a mapping")
    return data


def _dump(data: Any) -> str:
    out = io.StringIO()
    _yaml().dump(data, out)
    return out.getvalue()


def _tags_of(value: object) -> list[str]:
    if isinstance(value, str):
        return [t for t in re.split(r"[,\s]+", value) if t]
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    return []


def _key(tag: str) -> str | None:
    try:
        return normalize_tag(tag)
    except ValueError:
        return None
