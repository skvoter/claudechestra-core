"""Running an external command without a shell, behind a Protocol tests can fake.

Used by ``claudechestra module add`` (``uv pip install``) and ``claudechestra service``
(``launchctl``).
"""

import subprocess
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

TAIL_LINES = 50
DEFAULT_TIMEOUT_S = 600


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

    def __init__(self, timeout_s: float = DEFAULT_TIMEOUT_S) -> None:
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
