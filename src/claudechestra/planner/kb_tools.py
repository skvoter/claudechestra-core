"""The planner's read-only KB tools, ``kb_search`` and ``kb_read``.

Claude may call them while planning, to find and read notes before proposing steps. They
are answered at once from a `KnowledgeReader` (no write method) and are never plan steps.
Every failure becomes an error result for Claude, never an exception for the planner.
"""

import json
from typing import Any

from anthropic.types.beta import BetaToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from claudechestra.interfaces import KnowledgeReader
from claudechestra.vault.kb import KBPathError

KB_SEARCH = "kb_search"
KB_READ = "kb_read"
KB_TOOL_NAMES = frozenset({KB_SEARCH, KB_READ})
MAX_READ_CHARS = 20_000


class _SearchInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        default="", description="Words that must all appear in the note's title or text."
    )
    tags: list[str] = Field(
        default_factory=list,
        description="Tags the note must all have, without '#'; 'project' also finds 'project/x'.",
    )
    scope: str | None = Field(
        default=None, description="A KB folder to search in, e.g. 'notes'. Omit for all of KB."
    )


class _ReadInputs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="The note's path relative to KB/, as kb_search returns it.")


KB_TOOLS: list[BetaToolParam] = [
    {
        "name": KB_READ,
        "description": (
            "Read a knowledge-base note's full text (read-only lookup while planning, not a "
            f"plan step). Long notes are cut at {MAX_READ_CHARS} characters."
        ),
        "input_schema": _ReadInputs.model_json_schema(),
    },
    {
        "name": KB_SEARCH,
        "description": (
            "Find knowledge-base notes by words and/or tags (read-only lookup while planning, "
            "not a plan step). Returns up to 20 notes as JSON: path, title, tags."
        ),
        "input_schema": _SearchInputs.model_json_schema(),
    },
]


def run_kb_tool(reader: KnowledgeReader, name: str, inputs: object) -> tuple[str, bool]:
    """Answer one KB tool call: ``(content, is_error)``."""
    try:
        if name == KB_SEARCH:
            return _search(reader, _SearchInputs.model_validate(inputs)), False
        if name == KB_READ:
            return _read(reader, _ReadInputs.model_validate(inputs)), False
        return f"unknown KB tool {name!r}", True
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'input'}: {err['msg']}" for err in e.errors()
        )
        return f"invalid input: {problems}", True
    except FileNotFoundError:
        return f"not found: {_path(inputs)}", True
    except (KBPathError, ValueError, OSError) as e:
        return str(e), True


def _search(reader: KnowledgeReader, inputs: _SearchInputs) -> str:
    if not inputs.query.strip() and not inputs.tags:
        raise ValueError("give a query or tags")
    hits = reader.search(inputs.query, inputs.scope, inputs.tags)
    return json.dumps(
        [{"path": h.path, "title": h.title, "tags": list(h.tags)} for h in hits],
        ensure_ascii=False,
    )


def _read(reader: KnowledgeReader, inputs: _ReadInputs) -> str:
    text = reader.read(inputs.path)
    if len(text) <= MAX_READ_CHARS:
        return text
    return (
        f"{text[:MAX_READ_CHARS]}\n[truncated: the note has {len(text)} characters; "
        f"showing the first {MAX_READ_CHARS}]"
    )


def _path(inputs: object) -> Any:
    return inputs.get("path") if isinstance(inputs, dict) else None
