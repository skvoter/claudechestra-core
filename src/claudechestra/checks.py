"""Running a skill's optional ``check`` (``CheckedSkill``) in the planner and the runner.

The context holds the module's settings, a read-only KB and an ``exists`` that answers only
inside the read roots, with the path jail's own resolution.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel

from claudechestra.interfaces import CheckContext, CheckedSkill, KnowledgeReader, Skill
from claudechestra.models import NoteRef
from claudechestra.runner.jail import readable_path


class ReadOnlyKnowledge:
    """A `KnowledgeReader` view of any KB: no ``write``, even on a writable KB."""

    def __init__(self, kb: KnowledgeReader) -> None:
        self._kb = kb

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        return self._kb.search(query, scope, tags)

    def read(self, path: str) -> str:
        return self._kb.read(path)

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        return self._kb.list_notes(scope)


class _NoNotes:
    """An empty `KnowledgeReader`, for a planner without a KB."""

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        return []

    def read(self, path: str) -> str:
        raise FileNotFoundError(path)

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        return []


NO_NOTES: KnowledgeReader = _NoNotes()


@dataclass(frozen=True)
class StepCheckContext:
    """Implements `CheckContext`."""

    settings: BaseModel
    kb: KnowledgeReader
    read_roots: tuple[Path, ...]

    def exists(self, path: str | Path) -> bool:
        resolved = readable_path(path, self.read_roots)
        return resolved is not None and resolved.exists()


def run_check(skill: Skill, inputs: BaseModel, ctx: CheckContext) -> str | None:
    """The reason a step is refused, or ``None`` if it passes or the skill has no ``check``."""
    if not isinstance(skill, CheckedSkill):
        return None
    try:
        skill.check(inputs, ctx)
    except ValueError as e:
        return str(e)
    except Exception as e:
        return f"check failed: {type(e).__name__}: {e}"
    return None
