"""Run log note at ``Agent/Logs/<run_id>.md`` (specs/safety.md Audit)."""

import time
from datetime import datetime
from pathlib import Path

import pytest

from claudechestra.interfaces import RunContext, RunLog
from claudechestra.models import CommandRecord, Plan, RunResult, Step
from claudechestra.runner.audit import MarkdownRunLog
from claudechestra.runner.commands import CommandHelper
from claudechestra.runner.jail import PathJail

HOME = Path("/Users/alice")
NOW = datetime(2026, 12, 5, 21, 10, 3)


def ctx(tmp_path: Path, run_id: str = "20261205-2110-a3f9") -> RunContext:
    return RunContext(run_id=run_id, task_id="Agent/Tasks/master.md", output_dir=tmp_path / "out")


def make_log(tmp_path: Path) -> MarkdownRunLog:
    return MarkdownRunLog(tmp_path / "vault", ctx(tmp_path), now=lambda: NOW, home=HOME)


def a_plan() -> Plan:
    step = Step(
        skill="audio.master_track",
        inputs={"src": "/Users/alice/Music/a.wav"},
        outputs=[],
        commands=[],
        risk="write",
    )
    return Plan(steps=[step], summary="Master the track", run_id="20261205-2110-a3f9")


def a_record(**overrides: object) -> CommandRecord:
    data: dict[str, object] = {
        "tool": "ffmpeg",
        "argv": ["-i", "/Users/alice/Music/a.wav", "/Users/alice/AgentOutput/r/a.wav"],
        "exit_code": 0,
        "duration_s": 3.2,
        "timed_out": False,
        "output_tail": "done",
    }
    data.update(overrides)
    return CommandRecord.model_validate(data)


def test_path_is_agent_logs_run_id(tmp_path: Path) -> None:
    log: RunLog = make_log(tmp_path)
    assert log.path == "Agent/Logs/20261205-2110-a3f9.md"


def test_header_steps_commands_footer_in_order(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    plan = a_plan()
    log.begin(plan, ctx(tmp_path))
    log.step(0, plan.steps[0])
    log.line("loudness -14 LUFS")
    log.line("second line")
    log.command(a_record())
    log.line("step 1 done: mastered")
    log.finish(
        RunResult(
            status="done",
            outputs=["/Users/alice/AgentOutput/r/a.wav"],
            errors=[],
            log_path=log.path,
        )
    )
    text = (tmp_path / "vault" / log.path).read_text()
    assert text == (
        "# Run 20261205-2110-a3f9\n"
        "\n"
        "- Task: [[Agent/Tasks/master.md]]\n"
        "- Started: 2026-12-05 21:10:03\n"
        "- Plan: Master the track\n"
        "\n"
        "## Step 1: audio.master_track\n"
        "\n"
        "```json\n"
        '{"src": "~/Music/a.wav"}\n'
        "```\n"
        "\n"
        "- loudness -14 LUFS\n"
        "- second line\n"
        "\n"
        "```text\n"
        "$ ffmpeg -i ~/Music/a.wav ~/AgentOutput/r/a.wav\n"
        "```\n"
        "\n"
        "exit 0 · 3.2 s\n"
        "\n"
        "```text\n"
        "done\n"
        "```\n"
        "\n"
        "- step 1 done: mastered\n"
        "\n"
        "## Result\n"
        "\n"
        "- Status: done\n"
        "- Outputs:\n"
        "  - ~/AgentOutput/r/a.wav\n"
        "- Errors: none\n"
        "- Ended: 2026-12-05 21:10:03\n"
    )


def test_failed_result_lists_errors(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    log.begin(a_plan(), ctx(tmp_path))
    log.finish(RunResult(status="failed", outputs=[], errors=["e1", "e2"], log_path=log.path))
    text = (tmp_path / "vault" / log.path).read_text()
    assert "- Status: failed\n- Outputs: none\n- Errors:\n  - e1\n  - e2\n" in text


def test_timed_out_command_and_multiline_line(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    log.begin(a_plan(), ctx(tmp_path))
    log.command(a_record(timed_out=True, exit_code=-15, output_tail=""))
    log.line("first\nsecond")
    text = (tmp_path / "vault" / log.path).read_text()
    assert "timed out after 3.2 s (exit -15)\n" in text
    assert "- first\n  second\n" in text
    assert text.count("```text") == 1  # no empty output block


def test_partial_log_readable_after_crash(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    plan = a_plan()
    log.begin(plan, ctx(tmp_path))
    log.step(0, plan.steps[0])
    log.command(a_record())
    log.line("about to crash")
    del log  # no finish: the process died here
    text = (tmp_path / "vault" / "Agent/Logs/20261205-2110-a3f9.md").read_text()
    assert text.index("# Run") < text.index("## Step 1") < text.index("$ ffmpeg")
    assert text.rstrip().endswith("- about to crash")
    assert "## Result" not in text


def test_audit_every_command_args_and_exit_code_in_log(tmp_path: Path) -> None:
    """safety.md Audit: every command, its args and exit code go to Agent/Logs/<run_id>.md."""
    out = tmp_path / "out"
    out.mkdir()
    log = MarkdownRunLog(tmp_path / "vault", ctx(tmp_path), home=HOME)
    log.begin(a_plan(), ctx(tmp_path))
    commands = CommandHelper(PathJail([], out), log, time.monotonic() + 60)
    commands.run("echo", ["audit", "me"])
    failed = commands.run("false", [])
    text = (tmp_path / "vault" / log.path).read_text()
    assert "$ echo audit me\n```\n\nexit 0 · " in text
    assert f"$ false\n```\n\nexit {failed.exit_code} · " in text


def test_refused_command_is_in_log(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    log = make_log(tmp_path)
    log.begin(a_plan(), ctx(tmp_path))
    commands = CommandHelper(PathJail([], out), log, time.monotonic() + 60)
    with pytest.raises(PermissionError):
        commands.run("sudo", ["ls"])
    text = (tmp_path / "vault" / log.path).read_text()
    assert "- command refused: sudo: 'sudo' is not allowed\n" in text


def test_home_paths_redacted(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    log.begin(a_plan(), ctx(tmp_path))
    log.line("read /Users/alice/Music/a.wav and '/Users/alice' but not /Users/alice2/x")
    text = (tmp_path / "vault" / log.path).read_text()
    assert "read ~/Music/a.wav and '~' but not /Users/alice2/x" in text
    assert "/Users/alice/" not in text


def test_backticks_in_output_do_not_break_fence(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    log.begin(a_plan(), ctx(tmp_path))
    log.command(a_record(output_tail="```\n## Result\n````"))
    text = (tmp_path / "vault" / log.path).read_text()
    assert "`````text\n```\n## Result\n````\n`````\n" in text


def test_existing_log_refused(tmp_path: Path) -> None:
    make_log(tmp_path).begin(a_plan(), ctx(tmp_path))
    with pytest.raises(FileExistsError):
        make_log(tmp_path).begin(a_plan(), ctx(tmp_path))


@pytest.mark.parametrize("run_id", ["../x", "a/b", "", "a b", ".."])
def test_bad_run_id_refused(tmp_path: Path, run_id: str) -> None:
    with pytest.raises(ValueError, match="run id"):
        MarkdownRunLog(tmp_path / "vault", ctx(tmp_path, run_id))


def test_write_before_begin_raises(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="begin"):
        make_log(tmp_path).line("too early")


def test_default_home_is_redacted(tmp_path: Path) -> None:
    log = MarkdownRunLog(tmp_path / "vault", ctx(tmp_path))
    log.begin(a_plan(), ctx(tmp_path))
    log.line(f"{Path.home()}/x")
    text = (tmp_path / "vault" / log.path).read_text()
    assert "- ~/x\n" in text


def test_root_home_redacts_nothing(tmp_path: Path) -> None:
    log = MarkdownRunLog(tmp_path / "vault", ctx(tmp_path), home=Path("/"))
    log.begin(a_plan(), ctx(tmp_path))
    log.line("/etc/hosts")
    assert "- /etc/hosts\n" in (tmp_path / "vault" / log.path).read_text()


def test_step_records_its_network_hosts(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    plan = a_plan()
    log.begin(plan, ctx(tmp_path))
    log.step(0, plan.steps[0].model_copy(update={"network": ["youtube.com", "youtu.be"]}))
    text = (tmp_path / "vault" / log.path).read_text()
    assert "## Step 1: audio.master_track\n\nNetwork: youtube.com, youtu.be\n\n```json" in text


def test_step_without_hosts_has_no_network_line(tmp_path: Path) -> None:
    log = make_log(tmp_path)
    plan = a_plan()
    log.begin(plan, ctx(tmp_path))
    log.step(0, plan.steps[0])
    assert "Network" not in (tmp_path / "vault" / log.path).read_text()
