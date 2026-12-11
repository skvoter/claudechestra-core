"""Path jail: the core policy for which files a skill may touch (specs/safety.md).

Skills read only inside the read roots or the run's output dir, create only new files
(in the output dir or beside inputs in a read root), never overwrite or delete, and move
files only into folders this run created.
"""

import errno
import os
from collections.abc import Callable, Sequence
from pathlib import Path, PurePath
from typing import BinaryIO

_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW


def vault_overlaps(read_roots: Sequence[Path], vault: Path) -> list[Path]:
    """The read roots (as given) that are, are inside, or contain the vault, after resolving.

    The vault is never a read root (skills reach notes only through ``kb``): ``LocalRunner``
    refuses to start with any, and ``doctor`` reports them.
    """
    resolved_vault = Path(vault).resolve()
    return [
        root
        for root in read_roots
        if (r := Path(root).resolve()).is_relative_to(resolved_vault)
        or resolved_vault.is_relative_to(r)
    ]


def readable_path(path: str | Path, roots: Sequence[Path]) -> Path | None:
    """The resolved path if it is absolute and inside one of ``roots``, else ``None``.

    The same resolution and containment test as the jail's reads; never raises for a bad path.
    """
    try:
        resolved = _resolve(path, "read")
    except JailPolicyError:
        return None
    if any(_inside(resolved, Path(root).resolve()) for root in roots):
        return resolved
    return None


class JailPolicyError(PermissionError):
    """A file operation broke a path-jail rule; the message names the rule."""


class PathJail:
    """Checks paths against the jail rules. Pure policy apart from reading file metadata."""

    def __init__(self, read_roots: Sequence[Path], output_dir: Path) -> None:
        self._read_roots = [Path(r).resolve() for r in read_roots]
        self._output_dir = Path(output_dir).resolve()
        self._created_dirs: set[tuple[int, int]] = set()

    @property
    def output_dir(self) -> Path:
        return self._output_dir

    def check_read(self, path: str | Path) -> Path:
        """Return the resolved path if it is inside a read root or the output dir."""
        resolved = _resolve(path, "read")
        if not self._in_jail(resolved):
            raise JailPolicyError(
                f"read refused: {resolved} is outside the read roots and the output dir"
            )
        return resolved

    def check_new_file(self, path: str | Path) -> Path:
        """Return the resolved path if a new file may be created there. Creates nothing."""
        return self._check_new(path, "write")

    def check_new_dir(self, path: str | Path) -> Path:
        """Return the resolved path if a new folder may be created there. Creates nothing."""
        return self._check_new(path, "make_dir")

    def record_created_dir(self, path: Path) -> None:
        """Remember a folder created by this run; only these accept moves."""
        self._created_dirs.add(_identity(path))

    def check_move(self, src: str | Path, dst_dir: str | Path) -> Path:
        """Return the destination path for moving ``src`` into ``dst_dir``."""
        source = self.check_read(src)
        if not source.is_file():
            raise JailPolicyError(f"move refused: {source} is not a regular file")
        target_dir = _resolve(dst_dir, "move")
        if not target_dir.is_dir() or _identity(target_dir) not in self._created_dirs:
            raise JailPolicyError(f"move refused: {target_dir} is not a folder created by this run")
        target = target_dir / source.name
        if os.path.lexists(target):
            raise JailPolicyError(f"move refused: {target} already exists")
        return target

    def _check_new(self, path: str | Path, action: str) -> Path:
        resolved = _resolve(path, action)
        if os.path.lexists(resolved):
            raise JailPolicyError(f"{action} refused: {resolved} already exists")
        if not self._in_jail(resolved.parent):
            raise JailPolicyError(
                f"{action} refused: {resolved.parent} is not the output dir or inside a read root"
            )
        if not resolved.parent.is_dir():
            raise JailPolicyError(f"{action} refused: folder {resolved.parent} does not exist")
        return resolved

    def _in_jail(self, resolved: Path) -> bool:
        return any(_inside(resolved, root) for root in (self._output_dir, *self._read_roots))


class JailedFiles:
    """The ``Files`` API a skill gets: every method checks the jail first.

    There is deliberately no delete, overwrite, chmod or rename-in-place.
    """

    def __init__(self, jail: PathJail, *, link: Callable[[Path, Path], None] = os.link) -> None:
        self._jail = jail
        self._link = link

    def read_bytes(self, path: str | Path) -> bytes:
        with self.open_read(path) as f:
            return f.read()

    def read_text(self, path: str | Path) -> str:
        return self.read_bytes(path).decode("utf-8")

    def open_read(self, path: str | Path) -> BinaryIO:
        resolved = self._jail.check_read(path)
        fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW)
        return open(fd, "rb")  # the caller owns (and closes) the file object

    def write_new(self, path: str | Path, data: bytes | str) -> Path:
        resolved = self._jail.check_new_file(path)
        payload = data.encode("utf-8") if isinstance(data, str) else data
        try:
            fd = os.open(resolved, _CREATE_FLAGS, 0o644)
        except FileExistsError as e:
            raise JailPolicyError(f"write refused: {resolved} already exists") from e
        with open(fd, "wb") as f:
            f.write(payload)
        return resolved

    def output_path(self, name: str) -> Path:
        relative = PurePath(name)
        if not name or relative.is_absolute() or ".." in relative.parts:
            raise JailPolicyError(
                f"output_path refused: {name!r} must be a relative name without '..'"
            )
        return self._jail.output_dir / relative

    def make_dir(self, path: str | Path) -> Path:
        resolved = self._jail.check_new_dir(path)
        try:
            resolved.mkdir()
        except FileExistsError as e:
            raise JailPolicyError(f"make_dir refused: {resolved} already exists") from e
        self._jail.record_created_dir(resolved)
        return resolved

    def move(self, src: str | Path, dst_dir: str | Path) -> Path:
        source = self._jail.check_read(src)
        target = self._jail.check_move(source, dst_dir)
        try:
            self._link(source, target)  # fails if target exists: never overwrites
        except FileExistsError as e:
            raise JailPolicyError(f"move refused: {target} already exists") from e
        except OSError as e:
            if e.errno == errno.EXDEV:
                raise JailPolicyError(
                    f"move refused: {source} -> {target} across volumes not supported"
                ) from e
            raise
        os.unlink(source)
        return target

    def exists(self, path: str | Path) -> bool:
        return self._jail.check_read(path).exists()

    def list_dir(self, path: str | Path) -> list[Path]:
        return sorted(self._jail.check_read(path).iterdir())


def _resolve(path: str | Path, action: str) -> Path:
    if not str(path) or not Path(path).is_absolute():
        raise JailPolicyError(f"{action} refused: {str(path)!r} must be an absolute path")
    return Path(path).resolve(strict=False)


def _inside(resolved: Path, root: Path) -> bool:
    """Tell whether ``resolved`` lies inside ``root`` (both already resolved).

    Lexical containment first. Then, for case-insensitive filesystems where ``resolve``
    keeps the caller's spelling, check whether an existing ancestor is the same folder
    on disk as ``root``; this can only accept paths that really are inside it.
    """
    if resolved.is_relative_to(root):
        return True
    if not root.exists():
        return False
    existing = resolved
    while not os.path.lexists(existing) and existing != existing.parent:
        existing = existing.parent
    return any(os.path.samefile(a, root) for a in (existing, *existing.parents))


def _identity(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_dev, st.st_ino)
