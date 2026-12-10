"""Copy an enabled module's ``kb_seed/`` starter notes into ``KB/<module id>/``, once.

``seed_files`` and ``plan_seed`` are pure; ``SeedLedger`` remembers what was seeded, so a
starter note the owner deleted is never brought back; ``KbSeeder`` writes the notes and is a
``TouchedPaths`` source for the agent commit. Only the daemon seeds, inside a poll cycle, so
every vault write still goes through its own commits.
"""

import json
import logging
import os
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path

from claudechestra.interfaces import KnowledgeBase, Notifier
from claudechestra.models import Event, EventKind
from claudechestra.modules.loader import ModuleReport

log = logging.getLogger(__name__)

SEED_DIR = "kb_seed"
LEDGER_FILE = "seeded.json"


def seed_files(package: str) -> dict[str, str]:
    """Every visible ``.md`` under ``<package>/kb_seed/``, by path relative to it; ``{}`` if none.

    Other files are skipped with a warning: ``KB/`` holds markdown notes only.
    """
    root = resources.files(package) / SEED_DIR
    if not root.is_dir():
        return {}
    files: dict[str, str] = {}
    _collect(root, "", files, package)
    return dict(sorted(files.items()))


def _collect(folder: Traversable, prefix: str, files: dict[str, str], package: str) -> None:
    for entry in folder.iterdir():
        if entry.name.startswith("."):
            continue
        rel = f"{prefix}{entry.name}"
        if entry.is_dir():
            _collect(entry, f"{rel}/", files, package)
        elif entry.name.endswith(".md"):
            files[rel] = entry.read_text(encoding="utf-8")
        else:
            log.warning("%s: skipping %s/%s: only .md notes are seeded", package, SEED_DIR, rel)


def plan_seed(
    module_id: str,
    files: Mapping[str, str],
    exists: Callable[[str], bool],
    seeded: set[str],
) -> dict[str, str]:
    """KB path → seed file, for the files neither in the vault nor seeded before."""
    planned = {f"{module_id}/{rel}": rel for rel in files}
    return {kb: rel for kb, rel in planned.items() if kb not in seeded and not exists(kb)}


class SeedLedger:
    """``<state_dir>/seeded.json``: the KB paths seeded so far, by module id."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def seeded(self) -> set[str]:
        return {p for paths in self._read().values() for p in paths}

    def add(self, paths: Iterable[str]) -> None:
        data = self._read()
        for path in paths:
            module_id = path.split("/", 1)[0]
            data[module_id] = sorted({*data.get(module_id, []), path})
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=".seeded-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(dict(sorted(data.items())), f, indent=2)
                f.write("\n")
            os.replace(tmp, self._path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _read(self) -> dict[str, list[str]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.warning("cannot read %s, treating it as empty: %s", self._path, e)
            return {}
        if not isinstance(data, dict) or not all(
            isinstance(v, list) and all(isinstance(p, str) for p in v) for v in data.values()
        ):
            log.warning("cannot read %s, treating it as empty: unexpected shape", self._path)
            return {}
        return data


class KbSeeder:
    """Seeds enabled modules' starter notes; the paths are recorded once they are committed."""

    def __init__(
        self,
        modules: Sequence[ModuleReport],
        kb: KnowledgeBase,
        ledger: SeedLedger,
        notifier: Notifier,
        clock: Callable[[], datetime],
    ) -> None:
        self._modules = tuple(modules)
        self._kb = kb
        self._ledger = ledger
        self._notifier = notifier
        self._clock = clock
        self._written: list[str] = []
        """KB-relative paths written and not yet committed."""

    def seed(self) -> list[str]:
        """Write the missing starter notes; one change line per module that got any."""
        seeded = self._ledger.seeded()
        changes: list[str] = []
        for m in self._modules:
            if m.package is None:
                continue
            try:
                written = self._seed_one(m.id, m.package, seeded)
            except Exception:
                log.exception(
                    "seeding KB/%s/ from %s failed; trying again next start", m.id, m.package
                )
                continue
            if not written:
                continue
            notes = f"{len(written)} note{'' if len(written) == 1 else 's'}"
            changes.append(f"seeded KB/{m.id}/ ({notes})")
            log.info("seeded KB/%s/ from %s %s: %s", m.id, m.package, m.version, notes)
            self._notifier.notify(
                Event(
                    ts=self._clock(),
                    kind=EventKind.MODULE_SEEDED,
                    message=f"module {m.id} {m.version or '?'} seeded "
                    + ", ".join(f"KB/{p}" for p in written),
                )
            )
        return changes

    def _seed_one(self, module_id: str, package: str, seeded: set[str]) -> list[str]:
        files = seed_files(package)
        planned = plan_seed(module_id, files, self._exists, seeded)
        written: list[str] = []
        for kb_path, rel in planned.items():
            self._kb.write(kb_path, files[rel])
            written.append(kb_path)
            self._written.append(kb_path)
        return written

    def _exists(self, kb_path: str) -> bool:
        try:
            self._kb.read(kb_path)
        except FileNotFoundError:
            return False
        return True

    def touched_paths(self) -> list[str]:
        """Vault-relative paths of the notes written, for the agent commit."""
        return [f"KB/{p}" for p in self._written]

    def reset_touched(self) -> None:
        """Called after a successful commit: the written notes count as seeded from now on."""
        if self._written:
            self._ledger.add(self._written)
        self._written = []
