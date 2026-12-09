"""Default ``KnowledgeBase``: a plain folder of markdown notes under the vault's ``KB/``.

Every path is relative to ``KB/`` and is resolved (``..`` and symlinks followed) before
use; anything that ends up outside ``KB/`` is refused. Writes are atomic and recorded so
the caller can commit them.
"""

import os
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath

from claudechestra.models import NoteRef
from claudechestra.tags import normalize_tags, note_tags, tag_matches

KB_DIR = "KB"


class KBPathError(ValueError):
    """A knowledge-base path is empty, absolute, outside ``KB/`` or not allowed."""


class MarkdownKnowledgeBase:
    """Search, read and write markdown notes under ``<vault>/KB/``."""

    def __init__(self, vault: Path, *, max_results: int = 20) -> None:
        self._root = vault / KB_DIR
        self._max_results = max_results
        self._touched: set[str] = set()

    def search(
        self, query: str, scope: str | None = None, tags: Sequence[str] = ()
    ) -> list[NoteRef]:
        """Notes containing every query term and having every tag; title matches first.

        A tag also matches its nested tags (``project`` finds ``project/x``). With tags the
        query may be empty; with neither, nothing is found. A bad tag raises ``ValueError``.
        """
        terms = query.lower().split()
        wanted = normalize_tags(tags)
        if not terms and not wanted:
            return []
        hits: list[tuple[int, str, str, tuple[str, ...]]] = []
        for rel, text in self._notes(scope):
            title = _title(text, PurePosixPath(rel).stem)
            rank = _rank(terms, title, text)
            if rank is None:
                continue
            have = note_tags(text)
            if all(any(tag_matches(w, h) for h in have) for w in wanted):
                hits.append((rank, rel, title, have))
        hits.sort()
        return [
            NoteRef(path=p, title=t, tags=tags_) for _, p, t, tags_ in hits[: self._max_results]
        ]

    def list_notes(self, scope: str | None = None) -> list[NoteRef]:
        """Every note under ``scope`` (all of ``KB/`` when ``None``), sorted by path, no cap."""
        return sorted(
            (
                NoteRef(path=rel, title=_title(text, PurePosixPath(rel).stem), tags=note_tags(text))
                for rel, text in self._notes(scope)
            ),
            key=lambda ref: ref.path,
        )

    def _notes(self, scope: str | None) -> Iterator[tuple[str, str]]:
        """``(KB-relative path, text)`` of each visible ``.md`` note inside ``KB/`` under ``scope``.

        Hidden files and folders, other files and links leading outside ``KB/`` are skipped;
        a missing ``scope`` folder yields nothing, one outside ``KB/`` raises ``KBPathError``.
        """
        root = self._root.resolve()
        start = root if scope is None else self._resolve(scope, allow_root=True)
        if not start.is_dir():
            return
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for name in filenames:
                if name.startswith(".") or not name.endswith(".md"):
                    continue
                note = _contained(Path(dirpath) / name, root)
                if note is None or not note.is_file():
                    continue
                text = note.read_text(encoding="utf-8", errors="replace")
                yield (Path(dirpath) / name).relative_to(root).as_posix(), text

    def read(self, path: str) -> str:
        """Return the text of the note at ``path`` (relative to ``KB/``)."""
        with self._resolve(path).open(encoding="utf-8", newline="") as f:
            return f.read()

    def write(self, path: str, text: str) -> None:
        """Atomically create or replace the ``.md`` note at ``path`` (relative to ``KB/``)."""
        target = self._resolve(path)
        if target.suffix != ".md":
            raise KBPathError(f"only .md notes may be written: {path!r}")
        # Phase 1 accepts the check-then-write race: only the owner and this process
        # write to the vault.
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".kb-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        root = self._root.resolve()
        self._touched.add(f"{KB_DIR}/{target.relative_to(root).as_posix()}")

    def touched_paths(self) -> list[str]:
        """Vault-relative paths written so far (``KB/...``), sorted, for committing."""
        return sorted(self._touched)

    def _resolve(self, path: str, *, allow_root: bool = False) -> Path:
        if not path or path.startswith("~") or PurePosixPath(path).is_absolute():
            raise KBPathError(f"path must be relative to KB/: {path!r}")
        root = self._root.resolve()
        target = _contained(self._root / path, root)
        if target is None or (target == root and not allow_root):
            raise KBPathError(f"path is outside KB/: {path!r}")
        return target


def _contained(path: Path, root: Path) -> Path | None:
    """Resolve ``path``; return it if it lies inside ``root``, else ``None``."""
    try:
        resolved = path.resolve()
    except RuntimeError:  # symlink loop on Python 3.12
        return None
    if resolved.is_symlink():  # symlink loop on Python 3.13+: resolve stops at it
        return None
    return resolved if resolved.is_relative_to(root) else None


def _title(text: str, stem: str) -> str:
    """First ``# `` heading after optional frontmatter, else the file stem."""
    lines = text.splitlines()
    start = 0
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                start = i + 1
                break
    for line in lines[start:]:
        if line.startswith("# "):
            return line[2:].strip()
    return stem


def _rank(terms: list[str], title: str, text: str) -> int | None:
    """0 if every term is in the title, 1 if every term is in title or body, else None."""
    title_l = title.lower()
    if all(t in title_l for t in terms):
        return 0
    haystack = f"{title_l}\n{text.lower()}"
    if all(t in haystack for t in terms):
        return 1
    return None
