"""The launchd agent: the generated plist, and install/uninstall with a fake ``launchctl``."""

import plistlib
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from claudechestra.process import CommandOutput
from claudechestra.service import (
    CORE_LABEL,
    WAIT_POLL_S,
    WAIT_POLLS,
    AgentSpec,
    InstallOutcome,
    UninstallOutcome,
    agent_plist,
    core_agent,
    install_agent,
    plist_bytes,
    uninstall_agent,
)
from tests.fakes import FakeCommandRunner

HOME = Path("/Users/me")
PYTHON = Path("/Users/me/core/.venv/bin/python")
CONFIG = Path("/Users/me/.config/claudechestra/config.toml")
SYSTEM_PATH = ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
UID = 501
LOADED = CommandOutput(0, "state = running")
NOT_LOADED = CommandOutput(113, "Could not find service")
OK = CommandOutput(0, "")


def core_plist() -> dict[str, Any]:
    return agent_plist(core_agent(PYTHON, CONFIG, HOME))


# --- the plist --------------------------------------------------------------------------------


def test_core_plist_keys() -> None:
    data = core_plist()

    assert data["Label"] == "com.claudechestra.core" == CORE_LABEL
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] == {"SuccessfulExit": False}
    assert data["ProcessType"] == "Background"
    assert data["ThrottleInterval"] == 60
    assert "ExitTimeOut" not in data


def test_plist_path_finds_homebrew_tools() -> None:
    path = core_plist()["EnvironmentVariables"]["PATH"].split(":")

    assert path == SYSTEM_PATH


def test_core_program_arguments() -> None:
    assert core_plist()["ProgramArguments"] == [
        str(PYTHON),
        "-m",
        "claudechestra",
        "run",
        "--config",
        str(CONFIG),
    ]


def test_logs_go_to_launchd_log() -> None:
    data = core_plist()

    for key in ("StandardOutPath", "StandardErrorPath"):
        assert data[key] == "/Users/me/Library/Logs/claudechestra/launchd.log"


def test_every_path_is_absolute() -> None:
    data = core_plist()

    paths = [data["ProgramArguments"][0], data["ProgramArguments"][-1]]
    paths += [data["StandardOutPath"], data["StandardErrorPath"]]
    assert all(Path(p).is_absolute() for p in paths)


def test_plist_round_trips() -> None:
    spec = core_agent(PYTHON, CONFIG, HOME)

    assert plistlib.loads(plist_bytes(spec)) == agent_plist(spec)


def test_relative_config_becomes_absolute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    spec = core_agent(PYTHON, Path("cfg/../config.toml"), HOME)

    assert spec.program_arguments[-1] == str(tmp_path / "config.toml")


def test_python_symlink_not_resolved(tmp_path: Path) -> None:
    link = tmp_path / "venv/bin/python"
    link.parent.mkdir(parents=True)
    link.symlink_to(sys.executable)

    spec = core_agent(link, CONFIG, HOME)

    assert spec.program_arguments[0] == str(link)


def test_config_symlink_not_resolved(tmp_path: Path) -> None:
    target = tmp_path / "dotfiles/config.toml"
    target.parent.mkdir()
    target.write_text("")
    link = tmp_path / "config.toml"
    link.symlink_to(target)

    spec = core_agent(PYTHON, link, HOME)

    assert spec.program_arguments[-1] == str(link)


# --- install and uninstall --------------------------------------------------------------------

LABEL = "com.claudechestra.test"
OLD = b"<plist>an older agent</plist>"
FAILED = CommandOutput(5, "Bootstrap failed: 5: Input/output error")


def spec(tmp_path: Path) -> AgentSpec:
    return AgentSpec(
        label=LABEL, program_arguments=["/usr/bin/true"], log_path=tmp_path / "Logs/launchd.log"
    )


def agents(tmp_path: Path) -> Path:
    return tmp_path / "LaunchAgents"


def plist_of(tmp_path: Path) -> Path:
    return agents(tmp_path) / f"{LABEL}.plist"


def write_plist(tmp_path: Path, content: bytes) -> Path:
    path = plist_of(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    return path


PRINT = ["launchctl", "print", f"gui/{UID}/{LABEL}"]
BOOTOUT = ["launchctl", "bootout", f"gui/{UID}/{LABEL}"]


def bootstrap(plist: Path) -> list[str]:
    return ["launchctl", "bootstrap", f"gui/{UID}", str(plist)]


def no_sleep(seconds: float) -> None:
    raise AssertionError(f"unexpected wait of {seconds} s")


class Sleeps:
    """A ``sleep`` that records each wait instead of waiting."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


class SnapshotRunner:
    """Answers from a script, in order, and records each launchctl subcommand together with
    the plist's bytes at that moment, so a test sees when the file was written."""

    def __init__(self, plist: Path, *outputs: CommandOutput) -> None:
        self.seen: list[tuple[str, bytes | None]] = []
        self._plist = plist
        self._outputs = list(outputs)

    def run(self, argv: Sequence[str]) -> CommandOutput:
        self.seen.append((argv[1], self._plist.read_bytes() if self._plist.exists() else None))
        return self._outputs.pop(0)


def test_install_fresh(tmp_path: Path) -> None:
    runner = FakeCommandRunner(NOT_LOADED, OK)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    plist = plist_of(tmp_path)
    assert outcome == InstallOutcome("installed", plist)
    assert runner.calls == [PRINT, bootstrap(plist)]
    assert plist.read_bytes() == plist_bytes(spec(tmp_path))
    assert (tmp_path / "Logs").is_dir()


def test_install_identical_and_loaded_changes_nothing(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, plist_bytes(spec(tmp_path)))
    before = plist.stat().st_mtime_ns
    runner = FakeCommandRunner(LOADED)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    assert outcome == InstallOutcome("unchanged", plist)
    assert runner.calls == [PRINT]
    assert plist.stat().st_mtime_ns == before


def test_install_identical_not_loaded_bootstraps(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, plist_bytes(spec(tmp_path)))
    runner = FakeCommandRunner(NOT_LOADED, OK)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    assert outcome == InstallOutcome("loaded", plist)
    assert runner.calls == [PRINT, bootstrap(plist)]


def test_install_different_and_loaded_boots_out_writes_then_bootstraps(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    new = plist_bytes(spec(tmp_path))
    runner = SnapshotRunner(plist, LOADED, OK, NOT_LOADED, OK)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner, sleep=no_sleep)

    assert outcome == InstallOutcome("updated", plist)
    assert runner.seen == [("print", OLD), ("bootout", OLD), ("print", OLD), ("bootstrap", new)]


def test_install_different_not_loaded_skips_bootout(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(NOT_LOADED, OK)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    assert outcome == InstallOutcome("updated", plist)
    assert runner.calls == [PRINT, bootstrap(plist)]
    assert plist.read_bytes() == plist_bytes(spec(tmp_path))


def test_install_missing_plist_but_loaded_boots_out_first(tmp_path: Path) -> None:
    runner = SnapshotRunner(plist_of(tmp_path), LOADED, OK, NOT_LOADED, OK)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner, sleep=no_sleep)

    assert outcome == InstallOutcome("installed", plist_of(tmp_path))
    assert [cmd for cmd, _ in runner.seen] == ["print", "bootout", "print", "bootstrap"]
    assert runner.seen[2][1] is None


def test_install_bootstrap_failure_keeps_plist(tmp_path: Path) -> None:
    runner = FakeCommandRunner(NOT_LOADED, FAILED)

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    plist = plist_of(tmp_path)
    assert outcome == InstallOutcome("installed", plist, error=FAILED.output)
    assert plist.read_bytes() == plist_bytes(spec(tmp_path))


def test_install_bootout_failure_writes_nothing(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, CommandOutput(1, "Boot-out failed: 9"))

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner)

    assert outcome == InstallOutcome("updated", plist, error="Boot-out failed: 9")
    assert runner.calls == [PRINT, BOOTOUT]
    assert plist.read_bytes() == OLD


def test_uninstall_loaded(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, OK, NOT_LOADED)

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner, sleep=no_sleep)

    assert outcome == UninstallOutcome("removed", plist)
    assert runner.calls == [PRINT, BOOTOUT, PRINT]
    assert not plist.exists()


def test_uninstall_plist_only(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(NOT_LOADED)

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner)

    assert outcome == UninstallOutcome("removed", plist)
    assert runner.calls == [PRINT]
    assert not plist.exists()


def test_uninstall_loaded_without_plist(tmp_path: Path) -> None:
    runner = FakeCommandRunner(LOADED, OK, NOT_LOADED)

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner, sleep=no_sleep)

    assert outcome == UninstallOutcome("removed", plist_of(tmp_path))
    assert runner.calls == [PRINT, BOOTOUT, PRINT]


def test_uninstall_not_installed(tmp_path: Path) -> None:
    runner = FakeCommandRunner(NOT_LOADED)

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner)

    assert outcome == UninstallOutcome("not_installed", plist_of(tmp_path))
    assert runner.calls == [PRINT]


def test_uninstall_bootout_failure_keeps_plist(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, CommandOutput(1, "Boot-out failed: 9"))

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner)

    assert outcome == UninstallOutcome("removed", plist, error="Boot-out failed: 9")
    assert plist.read_bytes() == OLD


Scenario = Callable[[Path, FakeCommandRunner], object]


@pytest.mark.parametrize(
    ("outputs", "scenario"),
    [
        ((NOT_LOADED, OK), lambda t, r: install_agent(spec(t), agents(t), UID, r)),
        ((LOADED, OK, NOT_LOADED, OK), lambda t, r: install_agent(spec(t), agents(t), UID, r)),
        ((LOADED, OK, NOT_LOADED), lambda t, r: uninstall_agent(LABEL, agents(t), UID, r)),
    ],
)
def test_every_call_is_launchctl_without_a_shell(
    tmp_path: Path, outputs: tuple[CommandOutput, ...], scenario: Scenario
) -> None:
    runner = FakeCommandRunner(*outputs)

    scenario(tmp_path, runner)

    assert runner.calls
    assert all(isinstance(argv, list) and argv[0] == "launchctl" for argv in runner.calls)


# --- waiting for launchd to drop a booted-out agent ---------------------------------------------

STILL_STOPPING = CommandOutput(0, "state = SIGTERMed")


def test_update_waits_until_the_old_agent_is_gone(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    new = plist_bytes(spec(tmp_path))
    runner = SnapshotRunner(plist, LOADED, OK, STILL_STOPPING, STILL_STOPPING, NOT_LOADED, OK)
    sleeps = Sleeps()

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner, sleep=sleeps)

    assert outcome == InstallOutcome("updated", plist)
    assert runner.seen == [
        ("print", OLD),
        ("bootout", OLD),
        ("print", OLD),
        ("print", OLD),
        ("print", OLD),
        ("bootstrap", new),
    ]
    assert sleeps.waits == [WAIT_POLL_S, WAIT_POLL_S]


def test_update_gives_up_if_the_old_agent_never_goes(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, OK, *[STILL_STOPPING] * WAIT_POLLS)
    sleeps = Sleeps()

    outcome = install_agent(spec(tmp_path), agents(tmp_path), UID, runner, sleep=sleeps)

    assert outcome.action == "updated"
    assert outcome.error == f"launchd is still stopping {LABEL} after 30 s; run the command again"
    assert plist.read_bytes() == OLD
    assert runner.calls == [PRINT, BOOTOUT, *[PRINT] * WAIT_POLLS]
    assert sleeps.waits == [WAIT_POLL_S] * WAIT_POLLS


def test_uninstall_waits_until_the_agent_is_gone(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, OK, STILL_STOPPING, NOT_LOADED)
    sleeps = Sleeps()

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner, sleep=sleeps)

    assert outcome == UninstallOutcome("removed", plist)
    assert runner.calls == [PRINT, BOOTOUT, PRINT, PRINT]
    assert sleeps.waits == [WAIT_POLL_S]
    assert not plist.exists()


def test_uninstall_gives_up_and_keeps_plist(tmp_path: Path) -> None:
    plist = write_plist(tmp_path, OLD)
    runner = FakeCommandRunner(LOADED, OK, *[STILL_STOPPING] * WAIT_POLLS)

    outcome = uninstall_agent(LABEL, agents(tmp_path), UID, runner, sleep=Sleeps())

    assert outcome.error is not None
    assert "still stopping" in outcome.error
    assert plist.read_bytes() == OLD
