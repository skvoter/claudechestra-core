"""Obsidian tag rules, shared by the KB search and the ``notes`` skills. Pure, no I/O.

A normalized tag is lowercase letters, digits, ``_`` and ``-``, with ``/`` for nesting
(``project/claudechestra``), and is not all digits. Obsidian compares tags case-insensitively.
"""

import re
from collections.abc import Iterable
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

TAG = re.compile(r"[a-z0-9_\-]+(/[a-z0-9_\-]+)*")
_INLINE = re.compile(r"(?<![^\s(\[])#([^\s#.,;:!?()\[\]{}\"'`]+)")
_FENCE = re.compile(r"^\s*(```|~~~)")


def normalize_tag(raw: str) -> str | None:
    """The normalized tag, ``None`` if nothing is left, ``ValueError`` if it is invalid."""
    tag = "-".join(raw.strip().lstrip("#").split()).lower()
    if not tag:
        return None
    if not TAG.fullmatch(tag) or tag.isdigit():
        raise ValueError(f"invalid tag {tag!r}: use letters, digits, _ - and / nesting")
    return tag


def normalize_tags(raws: Iterable[str]) -> list[str]:
    """Normalized tags in order, without empties and duplicates; ``ValueError`` on a bad one."""
    tags: list[str] = []
    for raw in raws:
        tag = normalize_tag(raw)
        if tag is not None and tag not in tags:
            tags.append(tag)
    return tags


def note_tags(text: str) -> tuple[str, ...]:
    """A note's tags: frontmatter ``tags`` first, then inline ``#tags`` outside code fences.

    Malformed frontmatter counts as no frontmatter tags; invalid tags are skipped.
    """
    lines = text.lstrip("﻿").splitlines()
    body_start = 0
    raws: list[str] = []
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                raws += _frontmatter_tags("\n".join(lines[1:i]))
                body_start = i + 1
                break
    in_fence = False
    for line in lines[body_start:]:
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence:
            raws += _INLINE.findall(line)
    tags: list[str] = []
    for raw in raws:
        try:
            tag = normalize_tag(raw)
        except ValueError:
            continue
        if tag is not None and tag not in tags:
            tags.append(tag)
    return tuple(tags)


def tag_matches(wanted: str, have: str) -> bool:
    """``have`` is ``wanted`` or nested under it (``project`` matches ``project/x``)."""
    return have == wanted or have.startswith(f"{wanted}/")


def _frontmatter_tags(block: str) -> list[str]:
    try:
        data: Any = YAML(typ="safe").load(block)
    except YAMLError:
        return []
    value = data.get("tags") if isinstance(data, dict) else None
    if isinstance(value, str):
        return re.split(r"[,\s]+", value)
    if isinstance(value, list):
        return [str(v) for v in value if v is not None]
    return []
