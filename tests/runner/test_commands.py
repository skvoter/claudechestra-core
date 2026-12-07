"""Command helper: the only way a skill runs an external tool (specs/safety.md, core.md).

| Rule                                     | Test                                               |
|------------------------------------------|----------------------------------------------------|
| Every command, args and exit code logged | test_echo_is_logged_with_args_and_exit_code_0      |
| Failures returned, not raised            | test_failing_command_returns_nonzero_and_is_logged |
| File args jail-checked before running    | test_read_outside_jail_refused_before_running      |
| Path-like args must be declared          | test_undeclared_path_args_refused                  |
| No sudo, denylisted tools, no shells     | test_denylisted_tools_refused                      |
| No uploads (rsync remote targets)        | test_rsync_remote_target_refused                   |
| Timeout from remaining run time          | test_command_past_deadline_is_killed_and_logged    |
"""

import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from claudechestra.interfaces import Commands, RunContext
from claudechestra.runner.commands import (
    DENYLIST,
    CommandHelper,
    CommandLog,
    CommandRefusedError,
)
from claudechestra.runner.jail import JailPolicyError, PathJail
from tests.fakes import FakeRunLog


@pytest.fixture
def out(tmp_path: Path) -> Path:
    path = tmp_path / "out"
    path.mkdir()
    return path


@pytest.fixture
def inputs(tmp_path: Path) -> Path:
    path = tmp_path / "inputs"
    path.mkdir()
    (path / "in.txt").write_text("input\n")
    return path


@pytest.fixture
def log(out: Path) -> FakeRunLog:
    return FakeRunLog(RunContext(run_id="r1", task_id="Agent/Tasks/t.md", output_dir=out))


def helper(
    inputs: Path,
    out: Path,
    log: CommandLog,
    *,
    budget_s: float = 60,
    which: Callable[[str], str | None] = shutil.which,
    env: dict[str, str] | None = None,
) -> CommandHelper:
    return CommandHelper(
        PathJail([inputs], out),
        log,
        time.monotonic() + budget_s,
        which=which,
        env=os.environ if env is None else env,
    )


def test_helper_satisfies_commands_and_run_log_satisfies_command_log(
    inputs: Path, out: Path, log: FakeRunLog
) -> None:
    commands: Commands = helper(inputs, out, log)
    command_log: CommandLog = log
    assert commands is not None
    assert command_log is log


def test_echo_is_logged_with_args_and_exit_code_0(inputs: Path, out: Path, log: FakeRunLog) -> None:
    result = helper(inputs, out, log).run("echo", ["hello", "world"])
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.output_tail == "hello world"
    assert log.entries == ["$ echo hello world -> 0"]


def test_failing_command_returns_nonzero_and_is_logged(
    inputs: Path, out: Path, log: FakeRunLog
) -> None:
    result = helper(inputs, out, log).run("false", [])
    assert result.exit_code != 0
    assert result.timed_out is False
    assert log.entries == [f"$ false -> {result.exit_code}"]


def test_declared_files_run(inputs: Path, out: Path, log: FakeRunLog) -> None:
    src = inputs / "in.txt"
    dst = out / "copy.txt"
    result = helper(inputs, out, log).run("cp", [src, str(dst)], reads=[src], writes=[str(dst)])
    assert result.exit_code == 0
    assert dst.read_text() == "input\n"


def test_read_outside_jail_refused_before_running(
    inputs: Path, out: Path, log: FakeRunLog, tmp_path: Path
) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    marker = out / "marker"
    with pytest.raises(JailPolicyError):
        helper(inputs, out, log).run("touch", [marker, outside], reads=[outside], writes=[marker])
    assert not marker.exists()
    assert len(log.entries) == 1
    assert log.entries[0].startswith("command refused: touch:")


def test_write_over_existing_file_refused(inputs: Path, out: Path, log: FakeRunLog) -> None:
    existing = inputs / "in.txt"
    with pytest.raises(JailPolicyError, match="already exists"):
        helper(inputs, out, log).run("touch", [existing], writes=[existing])
    assert existing.read_text() == "input\n"


@pytest.mark.parametrize(
    "arg",
    [
        Path("/etc/hosts"),
        "/etc/hosts",
        "~/Music/a.wav",
        "~",
    ],
)
def test_undeclared_path_args_refused(
    inputs: Path, out: Path, log: FakeRunLog, arg: str | Path
) -> None:
    with pytest.raises(CommandRefusedError, match="not declared"):
        helper(inputs, out, log).run("cat", [arg])
    assert log.entries[0].startswith("command refused: cat:")


def test_undeclared_path_inside_jail_also_refused(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError, match="not declared"):
        helper(inputs, out, log).run("cat", [str(inputs / "in.txt")])


def test_declared_path_string_allowed(inputs: Path, out: Path, log: FakeRunLog) -> None:
    src = str(inputs / "in.txt")
    result = helper(inputs, out, log).run("cat", [src], reads=[src])
    assert result.exit_code == 0
    assert result.output_tail == "input"


def test_tilde_path_cannot_be_declared(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(JailPolicyError, match="absolute"):
        helper(inputs, out, log).run("cat", ["~/x.txt"], reads=["~/x.txt"])


@pytest.mark.parametrize("tool", sorted(DENYLIST))
def test_denylisted_tools_refused(inputs: Path, out: Path, log: FakeRunLog, tool: str) -> None:
    def which(name: str) -> str:
        return f"/usr/bin/{name}"

    with pytest.raises(CommandRefusedError, match="is not allowed"):
        helper(inputs, out, log, which=which).run(tool, ["x"])
    assert log.entries == [f"command refused: {tool}: {tool!r} is not allowed"]


def test_denylist_covers_task_list_and_shells() -> None:
    expected = {"sudo", "rm", "mv", "dd", "curl", "wget", "ssh", "scp", "sh", "bash", "zsh"}
    expected |= {"dash", "ksh", "fish", "csh", "tcsh", "env", "xargs", "osascript"}
    assert expected <= DENYLIST


def test_denylist_is_case_insensitive(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError):
        helper(inputs, out, log, which=lambda n: "/bin/RM").run("RM", ["x"])


def test_symlink_to_denylisted_tool_refused(
    inputs: Path, out: Path, log: FakeRunLog, tmp_path: Path
) -> None:
    # Our own standalone ``rm``: the system one may be a multi-call binary (Ubuntu 26.04's
    # Rust coreutils), whose real path is named ``coreutils``, not ``rm``.
    rm = tmp_path / "bin" / "rm"
    rm.parent.mkdir()
    rm.write_text("#!/bin/sh\nexit 0\n")
    rm.chmod(0o755)
    alias = tmp_path / "harmless"
    alias.symlink_to(rm)
    victim = inputs / "in.txt"
    with pytest.raises(CommandRefusedError, match="'rm' is not allowed"):
        helper(inputs, out, log, which=lambda n: str(alias)).run("harmless", [])
    assert victim.exists()


@pytest.mark.parametrize("tool", ["/bin/echo", "echo x", "", "./echo", "-echo"])
def test_tool_must_be_bare_name(inputs: Path, out: Path, log: FakeRunLog, tool: str) -> None:
    with pytest.raises(CommandRefusedError, match="bare name"):
        helper(inputs, out, log).run(tool, [])


def test_denylist_covers_multicall_and_gnu_names() -> None:
    assert {"coreutils", "busybox", "toybox", "grm", "gmv", "gdd"} <= DENYLIST


def test_multicall_launcher_called_as_launcher_refused(
    inputs: Path, out: Path, log: FakeRunLog
) -> None:
    # ``coreutils rm x`` is ``rm x``: the launcher picks the tool from its first argument
    with pytest.raises(CommandRefusedError, match="'coreutils' is not allowed"):
        helper(inputs, out, log, which=lambda n: "/usr/bin/coreutils").run("coreutils", ["rm", "x"])
    assert log.entries == ["command refused: coreutils: 'coreutils' is not allowed"]


def test_symlink_to_multicall_launcher_refused(
    inputs: Path, out: Path, log: FakeRunLog, tmp_path: Path
) -> None:
    # Ubuntu 26.04: /usr/bin/rm is a symlink to the multi-call Rust coreutils binary
    launcher = tmp_path / "bin" / "coreutils"
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/sh\nexit 0\n")
    launcher.chmod(0o755)
    alias = tmp_path / "harmless"
    alias.symlink_to(launcher)

    with pytest.raises(CommandRefusedError, match="'coreutils' is not allowed"):
        helper(inputs, out, log, which=lambda n: str(alias)).run("harmless", [])


def test_multicall_names_case_insensitive(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError, match="'busybox' is not allowed"):
        helper(inputs, out, log, which=lambda n: "/bin/BusyBox").run("BusyBox", ["rm", "x"])


def test_unknown_tool_refused(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError, match="not found on PATH"):
        helper(inputs, out, log, which=lambda n: None).run("ffmpeg", [])


@pytest.mark.parametrize(
    "target",
    ["host:backup/", "user@host:/srv/x", "rsync://host/module", "host::module"],
)
def test_rsync_remote_target_refused(inputs: Path, out: Path, log: FakeRunLog, target: str) -> None:
    src = inputs / "in.txt"
    with pytest.raises(CommandRefusedError, match="remote target"):
        helper(inputs, out, log, which=lambda n: "/usr/bin/rsync").run(
            "rsync", ["-a", src, target], reads=[src]
        )


def test_rsync_local_copy_allowed(inputs: Path, out: Path, log: FakeRunLog) -> None:
    if shutil.which("rsync") is None:
        pytest.skip("rsync not installed")
    src = inputs / "in.txt"
    dst = out / "copy.txt"
    result = helper(inputs, out, log).run("rsync", ["-a", src, dst], reads=[src], writes=[dst])
    assert result.exit_code == 0
    assert dst.read_text() == "input\n"


def test_command_past_deadline_is_killed_and_logged(
    inputs: Path, out: Path, log: FakeRunLog
) -> None:
    started = time.monotonic()
    result = helper(inputs, out, log, budget_s=0.5).run("sleep", ["30"])
    assert time.monotonic() - started < 10
    assert result.timed_out is True
    assert log.entries == [f"$ sleep 30 -> {result.exit_code} timed out"]


def test_no_time_left_does_not_start(inputs: Path, out: Path, log: FakeRunLog) -> None:
    marker = out / "marker"
    commands = CommandHelper(PathJail([inputs], out), log, 50.0, clock=lambda: 100.0)
    result = commands.run("touch", [marker], writes=[marker])
    assert result.timed_out is True
    assert result.exit_code == -1
    assert not marker.exists()
    assert log.entries == [f"$ touch {marker} -> -1 timed out"]


def test_timeout_kills_the_tools_own_children(
    inputs: Path, out: Path, log: FakeRunLog, tmp_path: Path
) -> None:
    """Budgets grow until the wrapper got to start its child before the kill (slow under load)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "wrapper"
    # The child must not hold the output pipe: then a surviving child cannot keep the run
    # waiting, and only the process-group kill can make it gone.
    wrapper.write_text('#!/bin/sh\nsleep 300 >/dev/null 2>&1 &\necho $! > "$1"\nwait\n')
    wrapper.chmod(0o755)
    for budget_s in (1, 2, 4, 8):
        pid_file = out / f"pid-{budget_s}"
        started = time.monotonic()
        result = helper(inputs, out, log, budget_s=budget_s, which=lambda n: str(bin_dir / n)).run(
            "wrapper", [pid_file], writes=[pid_file]
        )
        if pid_file.exists():
            break
    else:
        pytest.fail("the wrapper never started its child within 8 s")
    assert result.timed_out is True
    assert time.monotonic() - started < budget_s + 10
    pid = int(pid_file.read_text())
    assert _gone(pid)


def test_kill_active_stops_running_tool(inputs: Path, out: Path, log: FakeRunLog) -> None:
    commands = helper(inputs, out, log)
    results = []
    thread = threading.Thread(target=lambda: results.append(commands.run("sleep", ["30"])))
    thread.start()
    for _ in range(200):
        if commands.running:
            break
        time.sleep(0.01)
    assert commands.running
    commands.kill_active()
    thread.join(10)
    assert not thread.is_alive()
    assert results[0].exit_code < 0
    assert not commands.running
    commands.kill_active()  # nothing running: a no-op


def test_output_tail_keeps_last_50_lines(inputs: Path, out: Path, log: FakeRunLog) -> None:
    result = helper(inputs, out, log).run("seq", ["1", "200"])
    assert result.output_tail.splitlines() == [str(n) for n in range(151, 201)]


def test_long_line_is_cut(inputs: Path, out: Path, log: FakeRunLog) -> None:
    result = helper(inputs, out, log).run("printf", ["x" * 5000])
    assert len(result.output_tail) < 1100
    assert result.output_tail.endswith("…")


def test_minimal_environment(inputs: Path, out: Path, log: FakeRunLog) -> None:
    env = {"PATH": os.environ["PATH"], "HOME": "/home/test", "SECRET_TOKEN": "s3cr3t"}
    result = helper(inputs, out, log, env=env).run("printenv", [])
    names = {line.split("=", 1)[0] for line in result.output_tail.splitlines()}
    assert "PATH" in names
    assert "HOME" in names
    assert "SECRET_TOKEN" not in names


def test_cwd_is_output_dir(inputs: Path, out: Path, log: FakeRunLog) -> None:
    result = helper(inputs, out, log).run("pwd", [])
    assert Path(result.output_tail).resolve() == out.resolve()


def _gone(pid: int, wait_s: float = 5) -> bool:
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_option_embedded_path_undeclared_refused(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError, match="not declared"):
        helper(inputs, out, log).run("echo", [f"--out={out / 'x'}"])
    assert log.entries[0].startswith("command refused: echo:")


def test_option_embedded_tilde_path_refused(inputs: Path, out: Path, log: FakeRunLog) -> None:
    with pytest.raises(CommandRefusedError, match="not declared"):
        helper(inputs, out, log).run("echo", ["--out=~/x"])


def test_option_embedded_declared_path_allowed(inputs: Path, out: Path, log: FakeRunLog) -> None:
    target = out / "x"
    result = helper(inputs, out, log).run("echo", [f"--out={target}"], writes=[target])
    assert result.exit_code == 0
    assert result.output_tail == f"--out={target}"


def test_option_without_path_allowed(inputs: Path, out: Path, log: FakeRunLog) -> None:
    result = helper(inputs, out, log).run("echo", ["--mode=fast", "a=b=/c"])
    assert result.exit_code == 0


def test_separate_option_path_still_needs_declaring(
    inputs: Path, out: Path, log: FakeRunLog
) -> None:
    with pytest.raises(CommandRefusedError, match="not declared"):
        helper(inputs, out, log).run("echo", ["-i", "/x"])
