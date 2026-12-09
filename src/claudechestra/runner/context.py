"""The ``SkillContext`` a step runs with: jailed files, module settings, a module-scoped KB."""

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from pydantic import BaseModel

from claudechestra.interfaces import Commands, Files, KnowledgeBase
from claudechestra.models import NoteRef
from claudechestra.vault.kb import KBPathError


@dataclass(frozen=True)
class StepContext:
    """Implements ``SkillContext``; holds nothing else (no vault path, config or secrets)."""

    settings: BaseModel
    files: Files
    kb: KnowledgeBase
    log: logging.Logger
    commands: Commands


class ScopedKnowledgeBase:
    """Reads and searches all of ``KB/``; writes only under ``KB/<module id>/``."""

    def __init__(self, kb: KnowledgeBase, module_id: str) -> None:
        self._kb = kb
        self._module_id = module_id

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        return self._kb.search(query, scope, tags)

    def read(self, path: str) -> str:
        return self._kb.read(path)

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        return self._kb.list_notes(scope)

    def write(self, path: str, text: str) -> None:
        parts = PurePosixPath(path).parts
        if (
            len(parts) < 2
            or parts[0] != self._module_id
            or ".." in parts
            or PurePosixPath(path).is_absolute()
        ):
            raise KBPathError(
                f"KB write refused: module {self._module_id!r} may write only under "
                f"KB/{self._module_id}/: {path!r}"
            )
        self._kb.write(path, text)
