"""Where ``claudechestra module add`` installs a module from, and how.

Parsing and the ``uv`` command line are pure; running a command goes through the
``CommandRunner`` Protocol, so tests use a fake and never install anything.
"""

import re
import subprocess
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

GITHUB = "github:"
PATH = "path:"
_NAME = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*")
TAIL_LINES = 50
INSTALL_TIMEOUT_S = 600


@dataclass(frozen=True)
class InstallSource:
    kind: Literal["github", "path"]
    target: str
    """What ``uv pip install`` gets: a ``git+https://`` URL or an absolute folder."""
    label: str
    """The source as the owner typed it."""


def parse_source(spec: str, cwd: Path) -> InstallSource:
    """``github:<owner>/<repo>[@<ref>]`` or ``path:<dir>``; ``ValueError`` for anything else."""
    if spec.startswith(GITHUB):
        repo, at, ref = spec.removeprefix(GITHUB).partition("@")
        parts = repo.split("/")
        if len(parts) != 2 or not all(_NAME.fullmatch(p) for p in parts):
            raise ValueError(f"expected github:<owner>/<repo>[@<ref>], got {spec!r}")
        if at and (not ref or ref.startswith("-") or any(c.isspace() for c in ref)):
            raise ValueError(f"bad ref {ref!r}: no spaces, not empty, not starting with '-'")
        target = f"git+https://github.com/{repo}" + (f"@{ref}" if at else "")
        return InstallSource(kind="github", target=target, label=spec)
    if spec.startswith(PATH):
        raw = spec.removeprefix(PATH)
        folder = (cwd / raw).resolve() if raw else None
        if folder is None or not folder.is_dir():
            raise ValueError(f"{raw!r} is not a folder")
        if not (folder / "pyproject.toml").is_file():
            raise ValueError(f"{folder} has no pyproject.toml: not a Python project")
        return InstallSource(kind="path", target=str(folder), label=spec)
    raise ValueError(f"expected github:<owner>/<repo> or path:<dir>, got {spec!r}")


def install_argv(source: InstallSource, python: str) -> list[str]:
    """``uv pip install`` into the environment of ``python``; editable for a local folder."""
    target = ["-e", source.target] if source.kind == "path" else [source.target]
    return ["uv", "pip", "install", "--python", python, *target]


@dataclass(frozen=True)
class CommandOutput:
    exit_code: int
    output: str
    """The last lines of stdout and stderr together."""


class CommandRunner(Protocol):
    def run(self, argv: Sequence[str]) -> CommandOutput:
        """Run ``argv`` (no shell) and return its exit code and output tail."""
        ...


class SubprocessRunner:
    """Runs a command without a shell; a missing tool is exit code 127, not an exception."""

    def __init__(self, timeout_s: float = INSTALL_TIMEOUT_S) -> None:
        self._timeout_s = timeout_s

    def run(self, argv: Sequence[str]) -> CommandOutput:
        try:
            proc = subprocess.run(
                list(argv),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=self._timeout_s,
                check=False,
            )
        except FileNotFoundError:
            return CommandOutput(127, f"{argv[0]}: command not found")
        except subprocess.TimeoutExpired:
            return CommandOutput(124, f"{argv[0]}: timed out after {self._timeout_s:g} s")
        tail = deque(proc.stdout.splitlines(), maxlen=TAIL_LINES)
        return CommandOutput(proc.returncode, "\n".join(tail))
