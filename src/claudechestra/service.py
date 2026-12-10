"""The launchd user agent that runs the daemon: its plist, and installing or removing it.

The plist is built in code (no template), so it is valid by construction and has one source.
``install_agent`` and ``uninstall_agent`` take any ``AgentSpec``, so another package (e.g.
claudechestra-monitoring) can install its own agent with them. ``launchctl`` runs through a
``CommandRunner`` with an argument list, in the user's ``gui/<uid>`` domain only: no shell,
no ``sudo``, and nothing outside ``~/Library/LaunchAgents/`` and the agent's log folder.
"""

import os
import plistlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from claudechestra.process import CommandRunner

CORE_LABEL = "com.claudechestra.core"
LAUNCHD_LOG = Path("Library/Logs/claudechestra/launchd.log")
"""Relative to the home folder: crash output; the daemon's own log is ``core.log`` next to it."""
LAUNCHD_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
"""launchd's default ``PATH`` lacks Homebrew, so tools like ``ffmpeg`` would not be found."""
THROTTLE_S = 60
WAIT_POLL_S = 0.5
WAIT_POLLS = 60
"""After ``bootout`` returns, launchd can hold the job a few seconds more (``state =
SIGTERMed``) and refuses to bootstrap it again; wait up to 30 s, past its 20 s exit timeout."""

Sleep = Callable[[float], None]


class AgentSpec(BaseModel):
    """What differs between agents; everything else in the plist is the same for all."""

    model_config = ConfigDict(frozen=True)

    label: str
    program_arguments: list[str]
    log_path: Path


def agent_plist(spec: AgentSpec) -> dict[str, Any]:
    """The agent's plist as a dict.

    - ``RunAtLoad``: start at login (and when bootstrapped).
    - ``KeepAlive = {SuccessfulExit: False}``: restart only after a non-zero exit (a crash or
      a startup error), never after a clean stop.
    - ``ThrottleInterval``: at most one restart a minute, e.g. while the config is broken.
    - ``ProcessType = Background``: a background job to the scheduler.
    - ``PATH``: includes Homebrew (``LAUNCHD_PATH``).
    - stdout and stderr go to ``log_path``, which catches crashes; normal logging is the
      program's own.
    """
    return {
        "Label": spec.label,
        "ProgramArguments": list(spec.program_arguments),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": THROTTLE_S,
        "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": LAUNCHD_PATH},
        "StandardOutPath": str(spec.log_path),
        "StandardErrorPath": str(spec.log_path),
    }


def plist_bytes(spec: AgentSpec) -> bytes:
    """The plist file's content: what is installed, compared and printed."""
    return plistlib.dumps(agent_plist(spec))


def core_agent(python: Path, config: Path, home: Path) -> AgentSpec:
    """The daemon's agent: ``<python> -m claudechestra run --config <config>``.

    ``python`` is used as given, not resolved: a venv's ``bin/python`` is a symlink, and only
    the link runs with the venv's packages. The config is made absolute (symlinks kept), so
    the agent reads the same file as the command that installed it.
    """
    return AgentSpec(
        label=CORE_LABEL,
        program_arguments=[
            str(python),
            "-m",
            "claudechestra",
            "run",
            "--config",
            os.path.abspath(config),
        ],
        log_path=home / LAUNCHD_LOG,
    )


def agents_dir(home: Path) -> Path:
    return home / "Library/LaunchAgents"


@dataclass(frozen=True)
class InstallOutcome:
    action: Literal["installed", "updated", "loaded", "unchanged"]
    """installed: new plist; updated: changed plist (a loaded agent was restarted); loaded:
    the plist was there but not loaded; unchanged: nothing to do."""
    plist: Path
    error: str | None = None
    """launchctl's output when it refused; the plist is then left as it was at that point."""


@dataclass(frozen=True)
class UninstallOutcome:
    action: Literal["removed", "not_installed"]
    plist: Path
    error: str | None = None
    """launchctl's output when ``bootout`` failed; the plist is then kept."""


def _service(uid: int, label: str) -> str:
    return f"gui/{uid}/{label}"


def _is_loaded(label: str, uid: int, runner: CommandRunner) -> bool:
    return runner.run(["launchctl", "print", _service(uid, label)]).exit_code == 0


def _bootout(label: str, uid: int, runner: CommandRunner, sleep: Sleep) -> str | None:
    """Stop and unload the agent (SIGTERM, then SIGKILL after launchd's exit timeout), and
    wait until launchd has dropped it. Returns an error message, or ``None``."""
    out = runner.run(["launchctl", "bootout", _service(uid, label)])
    if out.exit_code != 0:
        return out.output
    for _ in range(WAIT_POLLS):
        if not _is_loaded(label, uid, runner):
            return None
        sleep(WAIT_POLL_S)
    waited = WAIT_POLLS * WAIT_POLL_S
    return f"launchd is still stopping {label} after {waited:g} s; run the command again"


def install_agent(
    spec: AgentSpec,
    agents_dir: Path,
    uid: int,
    runner: CommandRunner,
    *,
    sleep: Sleep = time.sleep,
) -> InstallOutcome:
    """Write the plist and load it, doing only what is needed.

    An agent whose plist is unchanged and loaded is left alone (never restarted). A changed
    plist is booted out first if loaded (waiting until launchd has let go of it), so launchd
    picks up the new one.
    """
    plist = agents_dir / f"{spec.label}.plist"
    content = plist_bytes(spec)
    agents_dir.mkdir(parents=True, exist_ok=True)
    spec.log_path.parent.mkdir(parents=True, exist_ok=True)
    loaded = _is_loaded(spec.label, uid, runner)
    old = plist.read_bytes() if plist.exists() else None

    if old == content:
        if loaded:
            return InstallOutcome("unchanged", plist)
        action: Literal["installed", "updated", "loaded"] = "loaded"
    else:
        action = "installed" if old is None else "updated"
        if loaded and (error := _bootout(spec.label, uid, runner, sleep)) is not None:
            return InstallOutcome(action, plist, error)
        plist.write_bytes(content)

    out = runner.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)])
    return InstallOutcome(action, plist, None if out.exit_code == 0 else out.output)


def uninstall_agent(
    label: str,
    agents_dir: Path,
    uid: int,
    runner: CommandRunner,
    *,
    sleep: Sleep = time.sleep,
) -> UninstallOutcome:
    """Boot the agent out if loaded and delete its plist; nothing to do is not an error."""
    plist = agents_dir / f"{label}.plist"
    loaded = _is_loaded(label, uid, runner)
    if loaded and (error := _bootout(label, uid, runner, sleep)) is not None:
        return UninstallOutcome("removed", plist, error)
    if not loaded and not plist.exists():
        return UninstallOutcome("not_installed", plist)
    plist.unlink(missing_ok=True)
    return UninstallOutcome("removed", plist)
