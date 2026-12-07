"""Command helper: the one way a skill runs an external tool (specs/safety.md, core.md).

A tool is a bare name found on ``PATH`` and is never run through a shell. Denylisted tools
(``sudo``, ``rm``, shells, network tools, ...) and ``rsync`` to a remote target are refused.
File arguments are declared as ``reads``/``writes`` and checked by the run's path jail; any
argument that looks like a path (a ``Path``, or a string starting with ``/`` or ``~``, also
after the first ``=`` as in ``--out=/x``) must be declared. The tool runs in its own process
group, with a minimal environment, in the output dir, and is killed (with its children) when
the run's time is up. Every command is logged; a failing or timed-out command is returned,
not raised.
"""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Protocol

from claudechestra.models import CommandRecord, CommandResult
from claudechestra.runner.jail import PathJail

DENYLIST = frozenset(
    {
        # privilege, deletion, raw disk, network (specs/safety.md: no sudo, deletes, uploads)
        "sudo", "su", "doas", "rm", "mv", "dd", "curl", "wget", "ssh", "scp",
        # GNU coreutils from Homebrew: rm, mv and dd under their g-prefixed names
        "grm", "gmv", "gdd",
        # shells and launchers: no ``sh -c`` by another name
        "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "env", "xargs", "osascript",
        # multi-call binaries: ``coreutils rm x`` is ``rm x``
        "coreutils", "busybox", "toybox",
    }
)  # fmt: skip
"""Tools refused by name, compared case-insensitively on the name and its real path."""

TAIL_LINES = 50
MAX_LINE_CHARS = 1000
ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
"""The only environment variables a tool gets."""

_KILL_GRACE_S = 5.0
_RSYNC_REMOTE = re.compile(r"^(rsync://|[^/:]+:)")


class CommandRefusedError(PermissionError):
    """A command broke a command-helper rule; the message names the rule."""


class CommandLog(Protocol):
    """Where the helper records commands; ``RunLog`` satisfies it."""

    def command(self, record: CommandRecord) -> None:
        """Record a command that ran (or timed out before it could start)."""
        ...

    def line(self, text: str) -> None:
        """Record a line, e.g. a refused command."""
        ...


class CommandHelper:
    """Implements ``Commands`` for one run."""

    def __init__(
        self,
        jail: PathJail,
        log: CommandLog,
        deadline: float,
        *,
        which: Callable[[str], str | None] = shutil.which,
        clock: Callable[[], float] = time.monotonic,
        env: Mapping[str, str] = os.environ,
    ) -> None:
        self._jail = jail
        self._log = log
        self._deadline = deadline
        self._which = which
        self._clock = clock
        self._env = {k: env[k] for k in ENV_KEYS if k in env}
        self._active: subprocess.Popen[bytes] | None = None

    @property
    def running(self) -> bool:
        """Whether a tool is running now."""
        return self._active is not None

    def run(
        self,
        tool: str,
        args: Sequence[str | Path],
        *,
        reads: Sequence[str | Path] = (),
        writes: Sequence[str | Path] = (),
    ) -> CommandResult:
        argv = [str(a) for a in args]
        try:
            executable = self._check(tool, args, reads, writes)
        except PermissionError as e:
            self._log.line(f"command refused: {tool}: {e}")
            raise
        remaining = self._deadline - self._clock()
        if remaining <= 0:
            record = CommandRecord(
                tool=tool, argv=argv, exit_code=-1, duration_s=0.0, timed_out=True, output_tail=""
            )
        else:
            record = self._execute(tool, executable, argv, remaining)
        self._log.command(record)
        return CommandResult(
            exit_code=record.exit_code, output_tail=record.output_tail, timed_out=record.timed_out
        )

    def kill_active(self) -> None:
        """Kill the running tool and its children, if any (used when the run is stopped)."""
        proc = self._active
        if proc is not None:
            _kill_group(proc, signal.SIGKILL)

    def _check(
        self,
        tool: str,
        args: Sequence[str | Path],
        reads: Sequence[str | Path],
        writes: Sequence[str | Path],
    ) -> str:
        if not tool or "/" in tool or tool.startswith("-") or any(c.isspace() for c in tool):
            raise CommandRefusedError(f"tool must be a bare name, got {tool!r}")
        executable = self._which(tool)
        if executable is None:
            raise CommandRefusedError(f"{tool!r} not found on PATH")
        for name in (tool, Path(os.path.realpath(executable)).name):
            if name.casefold() in DENYLIST:
                raise CommandRefusedError(f"{name.casefold()!r} is not allowed")
        if Path(os.path.realpath(executable)).name.casefold() == "rsync" or tool == "rsync":
            for arg in args:
                if isinstance(arg, str) and _RSYNC_REMOTE.match(arg):
                    raise CommandRefusedError(f"rsync to a remote target is refused: {arg!r}")
        declared = {self._jail.check_read(p) for p in reads}
        declared |= {self._jail.check_new_file(p) for p in writes}
        for arg in args:
            path = _path_part(arg)
            if path is not None and Path(path).resolve(strict=False) not in declared:
                raise CommandRefusedError(
                    f"path argument {str(arg)!r} is not declared in reads or writes"
                )
        return executable

    def _execute(
        self, tool: str, executable: str, argv: list[str], timeout: float
    ) -> CommandRecord:
        started = time.monotonic()
        proc = subprocess.Popen(
            [executable, *argv],
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=self._jail.output_dir,
            env=self._env,
            start_new_session=True,
        )
        self._active = proc
        tail: deque[str] = deque(maxlen=TAIL_LINES)
        assert proc.stdout is not None
        reader = threading.Thread(target=_read_tail, args=(proc.stdout, tail), daemon=True)
        reader.start()
        timed_out = False
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_group(proc, signal.SIGTERM)
            try:
                proc.wait(_KILL_GRACE_S)
            except subprocess.TimeoutExpired:  # pragma: no cover - tool ignores SIGTERM
                _kill_group(proc, signal.SIGKILL)
                proc.wait()
        finally:
            self._active = None
        _kill_group(proc, signal.SIGKILL)  # leave nothing of this tool's group behind
        reader.join(_KILL_GRACE_S)
        proc.stdout.close()
        return CommandRecord(
            tool=tool,
            argv=argv,
            exit_code=proc.returncode,
            duration_s=round(time.monotonic() - started, 3),
            timed_out=timed_out,
            output_tail="\n".join(tail),
        )


def _path_part(arg: str | Path) -> str | Path | None:
    """The path an argument carries, if any: a ``Path``, or a string (or the part after its
    first ``=``, as in ``--out=/x``) starting with ``/`` or ``~``."""
    if isinstance(arg, Path):
        return arg
    for candidate in (arg, arg.partition("=")[2]):
        if candidate.startswith(("/", "~")):
            return candidate
    return None


def _read_tail(stream: IO[bytes], tail: deque[str]) -> None:
    for raw in stream:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + "…"
        tail.append(line)


def _kill_group(proc: subprocess.Popen[bytes], sig: signal.Signals) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)
