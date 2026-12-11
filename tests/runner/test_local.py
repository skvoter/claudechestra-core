"""Local runner: each specs/safety.md execution rule has a named ``test_safety_*`` test.

| Rule (safety.md)                       | Test                                                    |
|----------------------------------------|---------------------------------------------------------|
| Allowlist (enabled skills only)        | test_safety_allowlist_unknown_or_disabled_skill_refused |
| Refuse destructive                     | test_safety_refuse_destructive_step_runs_nothing        |
| Risk must match the skill              | test_safety_step_risk_must_match_skill_risk             |
| Timeout                                | test_safety_timeout_kills_child_and_fails               |
| One concurrent run                     | test_safety_one_run_at_a_time                           |
| nice priority                          | test_safety_nice_child_runs_at_lower_priority           |
| Path jail inside a run                 | test_safety_jail_write_outside_fails_step               |
| Vault is never a read root             | test_safety_vault_never_a_read_root                     |
| Skills write KB only under their module| test_safety_kb_writes_limited_to_module_folder          |
| Audit: commands in Agent/Logs/<run>.md | test_safety_audit_commands_in_run_log_file              |
"""

import os
import threading
import time
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pytest

from claudechestra.interfaces import RunContext, RunLog, Runner, SkillLookup
from claudechestra.models import CommandRecord, Plan, Risk, Step
from claudechestra.poller import TouchedPaths
from claudechestra.runner.audit import MarkdownRunLog
from claudechestra.runner.local import (
    CommandRan,
    Finished,
    LocalRunner,
    LogLine,
    Message,
    RunnerBusyError,
    StepDone,
    StepFailed,
    StepStarted,
    _ChildJob,
    _ChildStep,
    _execute,
)
from claudechestra.vault.kb import MarkdownKnowledgeBase
from tests.fakes import (
    FETCH_HOSTS,
    BrokenCheckSkill,
    CheckedPathSkill,
    CommandInputs,
    CommandSkill,
    DestructiveSkill,
    EscapeSkill,
    ExitSkill,
    FailSkill,
    FakeModuleSettings,
    FakeRunLog,
    FakeRunLogs,
    FetchSkill,
    KBWriteSkill,
    LogSkill,
    NameTextInputs,
    NiceProbeSkill,
    NoInputs,
    OffModuleSkill,
    PathInputs,
    SleepSkill,
    WriteFileSkill,
    fake_skill_registry,
    fake_step,
)


@dataclass
class Env:
    runner: LocalRunner
    logs: FakeRunLogs
    vault: Path
    inputs: Path
    out_root: Path
    kb: MarkdownKnowledgeBase

    def ctx(self, run_id: str = "run-1") -> RunContext:
        return RunContext(run_id=run_id, task_id="Tasks/t.md", output_dir=self.out_root / run_id)

    @property
    def log(self) -> FakeRunLog:
        return self.logs.logs[-1]


def make_env(tmp_path: Path, *, timeout_s: float = 60, niceness: int = 10) -> Env:
    vault = tmp_path / "vault"
    (vault / "KB").mkdir(parents=True)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    out_root = tmp_path / "AgentOutput"
    logs = FakeRunLogs()
    kb = MarkdownKnowledgeBase(vault)
    runner = LocalRunner(
        skills=fake_skill_registry(),
        read_roots=[inputs],
        vault=vault,
        kb=kb,
        run_log_factory=logs,
        timeout_s=timeout_s,
        niceness=niceness,
    )
    return Env(runner, logs, vault, inputs, out_root, kb)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return make_env(tmp_path)


def plan(*steps: Step, run_id: str = "run-1") -> Plan:
    return Plan(steps=list(steps), summary="test plan", run_id=run_id)


def test_protocols_are_satisfied(env: Env) -> None:
    runner: Runner = env.runner
    lookup: SkillLookup = fake_skill_registry()
    log: RunLog = FakeRunLog(env.ctx())
    assert runner is env.runner
    assert lookup is not None
    assert log.path == "Agent/Logs/run-1.md"


# --- end-to-end through a spawned run process ------------------------------------------------


def test_two_step_plan_writes_both_outputs(env: Env) -> None:
    ctx = env.ctx()
    result = env.runner.run(
        plan(
            fake_step(WriteFileSkill(), name="a.txt", text="A"),
            fake_step(WriteFileSkill(), name="b.txt", text="B"),
        ),
        ctx,
    )
    assert result.status == "done", result.errors
    assert result.errors == []
    assert result.outputs == [str(ctx.output_dir / "a.txt"), str(ctx.output_dir / "b.txt")]
    assert (ctx.output_dir / "a.txt").read_text() == "A"
    assert (ctx.output_dir / "b.txt").read_text() == "B"
    assert result.log_path == "Agent/Logs/run-1.md"
    assert env.log.entries == [
        "begin run-1",
        "step 1 fake.write",
        "step 1 done: wrote a.txt",
        "step 2 fake.write",
        "step 2 done: wrote b.txt",
        "finish done",
    ]
    assert env.log.result == result


def test_skill_log_lines_reach_the_run_log(env: Env) -> None:
    result = env.runner.run(
        plan(fake_step(LogSkill(), name="x", text="hello from skill")), env.ctx()
    )
    assert result.status == "done"
    assert any("hello from skill" in e for e in env.log.entries)


def test_safety_allowlist_unknown_or_disabled_skill_refused(env: Env) -> None:
    unknown = Step(skill="fake.nope", inputs={}, outputs=[], commands=[], risk="read")
    disabled = fake_step(OffModuleSkill(), name="x.txt")
    ctx = env.ctx()
    result = env.runner.run(plan(unknown, disabled), ctx)
    assert result.status == "failed"
    assert result.errors == [
        "step 1 (fake.nope): unknown, disabled or unavailable skill",
        "step 2 (off.write): unknown, disabled or unavailable skill",
    ]
    assert not ctx.output_dir.exists()
    assert env.log.entries[0] == "begin run-1"
    assert env.log.entries[-1] == "finish failed"


def test_safety_refuse_destructive_step_runs_nothing(env: Env) -> None:
    ctx = env.ctx()
    first = fake_step(WriteFileSkill(), name="a.txt", text="A")
    destructive_skill = fake_step(DestructiveSkill())
    destructive_step = fake_step(WriteFileSkill(), risk="destructive", name="b.txt")
    result = env.runner.run(plan(first, destructive_skill, destructive_step), ctx)
    assert result.status == "failed"
    assert result.errors == [
        "step 2 (fake.destroy): destructive steps are refused",
        "step 3 (fake.write): destructive steps are refused",
    ]
    assert not ctx.output_dir.exists()


@pytest.mark.parametrize(("skill", "claimed"), [(WriteFileSkill(), "read"), (FailSkill(), "write")])
def test_safety_step_risk_must_match_skill_risk(
    env: Env, skill: WriteFileSkill | FailSkill, claimed: Risk
) -> None:
    ctx = env.ctx()
    step = fake_step(skill, risk=claimed, name="a.txt")
    result = env.runner.run(plan(step), ctx)
    assert result.status == "failed"
    expected = (
        f"step 1 ({skill.name}): risk mismatch: step says {claimed!r}, "
        f"skill declares {skill.risk!r}"
    )
    assert result.errors == [expected]
    assert expected in env.log.entries
    assert not ctx.output_dir.exists()


def test_bad_inputs_refused_in_preflight(env: Env) -> None:
    ctx = env.ctx()
    result = env.runner.run(
        plan(
            fake_step(WriteFileSkill(), name="a.txt"),
            fake_step(WriteFileSkill(), text="no name"),
        ),
        ctx,
    )
    assert result.status == "failed"
    assert len(result.errors) == 1
    assert result.errors[0].startswith("step 2 (fake.write): invalid inputs: name: ")
    assert not ctx.output_dir.exists()


def test_failing_skill_stops_the_run_and_the_runner_survives(env: Env) -> None:
    ctx = env.ctx()
    result = env.runner.run(
        plan(fake_step(FailSkill()), fake_step(WriteFileSkill(), name="never.txt")), ctx
    )
    assert result.status == "failed"
    assert result.errors == ["step 1 (fake.fail): ValueError: boom"]
    assert not (ctx.output_dir / "never.txt").exists()
    assert "step 2 fake.write" not in env.log.entries

    again = env.runner.run(plan(fake_step(WriteFileSkill(), name="ok.txt")), env.ctx("run-2"))
    assert again.status == "done"


def test_crashing_child_fails_the_run(env: Env) -> None:
    result = env.runner.run(plan(fake_step(ExitSkill())), env.ctx())
    assert result.status == "failed"
    assert result.errors == ["run process exited with code 3 during step 1 (fake.exit)"]


def test_existing_output_dir_fails_before_running(env: Env) -> None:
    ctx = env.ctx()
    ctx.output_dir.mkdir(parents=True)
    result = env.runner.run(plan(fake_step(WriteFileSkill(), name="a.txt")), ctx)
    assert result.status == "failed"
    assert result.errors == [f"output dir already exists: {ctx.output_dir}"]
    assert list(ctx.output_dir.iterdir()) == []


def test_safety_timeout_kills_child_and_fails(tmp_path: Path) -> None:
    """Timeouts grow until step 1 had started before the kill (spawning is slow under load)."""
    for timeout_s in (1, 2, 4, 8):
        env = make_env(tmp_path / f"timeout-{timeout_s}", timeout_s=timeout_s)
        started = time.monotonic()
        result = env.runner.run(
            plan(fake_step(SleepSkill(), seconds=30), fake_step(WriteFileSkill(), name="x.txt")),
            env.ctx(),
        )
        if "step 1 fake.sleep" in env.log.entries:
            break
    else:
        pytest.fail("step 1 never started within an 8 s timeout")
    assert time.monotonic() - started < timeout_s + 10
    assert result.status == "failed"
    assert result.errors == [f"timeout after {timeout_s} s during step 1 (fake.sleep)"]
    assert not (env.ctx().output_dir / "x.txt").exists()


def test_timeout_message_in_minutes() -> None:
    from claudechestra.runner.local import _timeout_message

    assert _timeout_message(1800) == "timeout after 30 min"
    assert _timeout_message(90) == "timeout after 1.5 min"
    assert _timeout_message(1.5) == "timeout after 1.5 s"


def test_safety_one_run_at_a_time(env: Env) -> None:
    results = []
    first = threading.Thread(
        target=lambda: results.append(
            env.runner.run(plan(fake_step(SleepSkill(), seconds=2)), env.ctx("run-1"))
        )
    )
    first.start()
    try:
        deadline = time.monotonic() + 10
        while not env.logs.logs and time.monotonic() < deadline:
            time.sleep(0.01)
        assert env.logs.logs, "first run never started"
        with pytest.raises(RunnerBusyError):
            env.runner.run(plan(fake_step(WriteFileSkill(), name="x.txt")), env.ctx("run-2"))
    finally:
        first.join()
    assert results[0].status == "done"
    assert len(env.logs.logs) == 1
    assert not env.ctx("run-2").output_dir.exists()


def test_safety_nice_child_runs_at_lower_priority(env: Env) -> None:
    parent = os.getpriority(os.PRIO_PROCESS, 0)
    ctx = env.ctx()
    result = env.runner.run(plan(fake_step(NiceProbeSkill())), ctx)
    assert result.status == "done", result.errors
    assert int((ctx.output_dir / "nice.txt").read_text()) == min(parent + 10, 19)
    assert os.getpriority(os.PRIO_PROCESS, 0) == parent


def test_safety_jail_write_outside_fails_step(env: Env, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere" / "x.txt"
    target.parent.mkdir()
    result = env.runner.run(plan(fake_step(EscapeSkill(), path=str(target))), env.ctx())
    assert result.status == "failed"
    assert len(result.errors) == 1
    assert result.errors[0].startswith("step 1 (fake.escape): JailPolicyError: write refused")
    assert not target.exists()


def test_skill_may_write_beside_an_input(env: Env) -> None:
    beside = env.inputs / "song.mastered.txt"
    result = env.runner.run(plan(fake_step(EscapeSkill(), path=str(beside))), env.ctx())
    assert result.status == "done", result.errors
    assert beside.read_text() == "escaped"


def test_vault_files_are_not_readable_through_the_jail(env: Env) -> None:
    note = env.vault / "Tasks" / "t.md"
    note.parent.mkdir()
    note.write_text("task")
    result = env.runner.run(
        plan(fake_step(EscapeSkill(), path=str(note.parent / "new.md"))), env.ctx()
    )
    assert result.status == "failed"
    assert not (note.parent / "new.md").exists()


@pytest.mark.parametrize("where", ["same", "inside", "contains"])
def test_safety_vault_never_a_read_root(tmp_path: Path, where: str) -> None:
    vault = tmp_path / "home" / "vault"
    vault.mkdir(parents=True)
    root = {"same": vault, "inside": vault / "KB", "contains": tmp_path / "home"}[where]
    with pytest.raises(ValueError, match="vault"):
        LocalRunner(
            skills=fake_skill_registry(),
            read_roots=[tmp_path / "inputs", root],
            vault=vault,
            kb=MarkdownKnowledgeBase(vault),
            run_log_factory=FakeRunLogs(),
        )


def test_safety_kb_writes_limited_to_module_folder(env: Env) -> None:
    ok = env.runner.run(plan(fake_step(KBWriteSkill(), path="fake/a.md")), env.ctx("run-1"))
    assert ok.status == "done", ok.errors
    assert (env.vault / "KB" / "fake" / "a.md").read_text() == "# Note\n"

    refused = env.runner.run(plan(fake_step(KBWriteSkill(), path="other/b.md")), env.ctx("run-2"))
    assert refused.status == "failed"
    assert refused.errors[0].startswith("step 1 (fake.kb_write): KBPathError:")
    assert not (env.vault / "KB" / "other" / "b.md").exists()
    assert env.runner.touched_paths() == ["KB/fake/a.md"]


def test_reset_touched_forgets_kb_writes(env: Env) -> None:
    kb_source: TouchedPaths = env.runner  # LocalRunner is a poller commit source
    env.runner.run(plan(fake_step(KBWriteSkill(), path="fake/a.md")), env.ctx("run-1"))
    assert kb_source.touched_paths() == ["KB/fake/a.md"]

    kb_source.reset_touched()
    assert kb_source.touched_paths() == []

    env.runner.run(plan(fake_step(KBWriteSkill(), path="fake/b.md")), env.ctx("run-2"))
    assert kb_source.touched_paths() == ["KB/fake/b.md"]


def test_unpicklable_job_fails_without_running(env: Env) -> None:
    class LocalSkill(WriteFileSkill):  # defined in a function: a spawned child can't import it
        name = "fake.write"

    runner = LocalRunner(
        skills=_OneSkill(LocalSkill()),
        read_roots=[env.inputs],
        vault=env.vault,
        kb=env.kb,
        run_log_factory=env.logs,
    )
    result = runner.run(plan(fake_step(WriteFileSkill(), name="a.txt")), env.ctx())
    assert result.status == "failed"
    assert result.errors[0].startswith("could not start the run process: ")


class _OneSkill:
    def __init__(self, skill: WriteFileSkill) -> None:
        self._skill = skill

    def get(self, name: str) -> WriteFileSkill:
        return self._skill

    def settings_for(self, skill_name: str) -> FakeModuleSettings:
        return FakeModuleSettings()

    def network_for(self, skill_name: str) -> tuple[str, ...]:
        return ()


# --- the run process's step loop, in-process -------------------------------------------------


def _job(tmp_path: Path, *steps: _ChildStep) -> tuple[_ChildJob, MarkdownKnowledgeBase]:
    vault = tmp_path / "vault"
    (vault / "KB").mkdir(parents=True)
    out = tmp_path / "out"
    out.mkdir()
    kb = MarkdownKnowledgeBase(vault)
    return _ChildJob(steps=steps, read_roots=(), output_dir=out, kb=kb, niceness=10), kb


def test_execute_runs_steps_and_reports_messages(tmp_path: Path) -> None:
    settings = FakeModuleSettings()
    job, _ = _job(
        tmp_path,
        _ChildStep(0, WriteFileSkill(), settings, NameTextInputs(name="a.txt", text="A"), "fake"),
        _ChildStep(1, LogSkill(), settings, NameTextInputs(name="x", text="hi"), "fake"),
        _ChildStep(2, KBWriteSkill(), settings, PathInputs(path="fake/n.md"), "fake"),
    )
    sent: list[Message] = []
    _execute(job, sent.append)
    out = tmp_path / "out" / "a.txt"
    assert sent[0] == StepStarted(0)
    assert isinstance(sent[1], StepDone)
    assert sent[1].result.outputs == [str(out)]
    assert sent[2:5] == [StepStarted(1), LogLine("hi"), sent[4]]
    assert isinstance(sent[4], StepDone)
    assert sent[-1] == Finished(("KB/fake/n.md",))


def test_execute_stops_at_first_failure(tmp_path: Path) -> None:
    settings = FakeModuleSettings()
    job, _ = _job(
        tmp_path,
        _ChildStep(0, FailSkill(), settings, NoInputs(), "fake"),
        _ChildStep(1, WriteFileSkill(), settings, NameTextInputs(name="a.txt"), "fake"),
    )
    sent: list[Message] = []
    _execute(job, sent.append)
    assert sent == [StepStarted(0), StepFailed(0, "ValueError: boom"), Finished(())]


def test_execute_shares_one_jail_across_steps(tmp_path: Path) -> None:
    """A file written in step 1 exists for step 2, so writing it again is refused."""
    settings = FakeModuleSettings()
    job, _ = _job(
        tmp_path,
        _ChildStep(0, WriteFileSkill(), settings, NameTextInputs(name="a.txt"), "fake"),
        _ChildStep(1, WriteFileSkill(), settings, NameTextInputs(name="a.txt"), "fake"),
    )
    sent: list[Message] = []
    _execute(job, sent.append)
    assert isinstance(sent[3], StepFailed)
    assert "already exists" in sent[3].error


def test_execute_gives_skills_the_command_helper(tmp_path: Path) -> None:
    settings = FakeModuleSettings()
    job, _ = _job(
        tmp_path,
        _ChildStep(0, CommandSkill(), settings, CommandInputs(tool="echo", args=["hi"]), "fake"),
    )
    sent: list[Message] = []
    _execute(job, sent.append)
    assert sent[0] == StepStarted(0)
    assert isinstance(sent[1], CommandRan)
    assert sent[1].record == CommandRecord(
        tool="echo",
        argv=["hi"],
        exit_code=0,
        duration_s=sent[1].record.duration_s,
        timed_out=False,
        output_tail="hi",
    )
    assert isinstance(sent[2], StepDone)
    assert sent[2].result.message == "exit 0"


def test_execute_refused_command_fails_step_and_is_logged(tmp_path: Path) -> None:
    settings = FakeModuleSettings()
    job, _ = _job(
        tmp_path,
        _ChildStep(0, CommandSkill(), settings, CommandInputs(tool="sudo", args=["ls"]), "fake"),
    )
    sent: list[Message] = []
    _execute(job, sent.append)
    assert sent[1] == LogLine("command refused: sudo: 'sudo' is not allowed")
    assert sent[2] == StepFailed(0, "CommandRefusedError: 'sudo' is not allowed")


def test_safety_audit_commands_in_run_log_file(tmp_path: Path) -> None:
    env = make_env(tmp_path)
    runner = LocalRunner(
        skills=fake_skill_registry(),
        read_roots=[env.inputs],
        vault=env.vault,
        kb=env.kb,
        run_log_factory=partial(MarkdownRunLog, env.vault),
        timeout_s=60,
    )
    ctx = env.ctx("run-audit")
    result = runner.run(
        plan(
            fake_step(CommandSkill(), tool="echo", args=["audited"]),
            fake_step(CommandSkill(), tool="sudo", args=["ls"]),
            run_id="run-audit",
        ),
        ctx,
    )
    assert result.status == "failed"
    assert result.log_path == "Agent/Logs/run-audit.md"
    text = (env.vault / result.log_path).read_text()
    assert text.index("## Step 1: fake.command") < text.index("$ echo audited")
    assert "exit 0 · " in text
    assert text.index("## Step 2: fake.command") < text.index("command refused: sudo")
    assert "## Result\n\n- Status: failed\n" in text


def test_command_helper_shares_the_run_deadline(tmp_path: Path) -> None:
    """A tool outliving the run is killed by the helper before the runner kills the child."""
    # Timeouts grow until the run process started in time for the helper's deadline (run
    # deadline minus a 2 s grace) to come first; spawning is slow under load.
    for timeout_s in (3, 6, 12):
        env = make_env(tmp_path / f"timeout-{timeout_s}", timeout_s=timeout_s)
        started = time.monotonic()
        result = env.runner.run(
            plan(fake_step(CommandSkill(), tool="sleep", args=["30"])), env.ctx()
        )
        if any(e.startswith("$ sleep 30 -> ") and e.endswith("timed out") for e in env.log.entries):
            break
    else:
        pytest.fail("the helper's timeout never fired before the run's within a 12 s timeout")
    assert time.monotonic() - started < timeout_s + 12
    assert result.status == "done"


# --- skill checks before the run (task 043) -----------------------------------------------------


def test_refused_check_fails_the_run_before_any_step(env: Env) -> None:
    ctx = env.ctx()
    missing = env.inputs / "gone.wav"
    result = env.runner.run(
        plan(
            fake_step(WriteFileSkill(), name="a.txt", text="A"),
            fake_step(CheckedPathSkill(), path=str(missing)),
        ),
        ctx,
    )
    expected = f"step 2 (fake.checked): {missing} does not exist"
    assert result.status == "failed"
    assert result.errors == [expected]
    assert expected in env.log.entries
    assert not any(e.startswith("step 1 ") for e in env.log.entries)
    assert not ctx.output_dir.exists()


def test_crashing_check_fails_the_run_with_the_error(env: Env) -> None:
    ctx = env.ctx()
    result = env.runner.run(plan(fake_step(BrokenCheckSkill())), ctx)
    assert result.errors == [
        "step 1 (fake.broken_check): check failed: RuntimeError: check exploded"
    ]
    assert not ctx.output_dir.exists()


def test_passing_check_sees_read_roots_and_kb_then_runs(env: Env) -> None:
    song = env.inputs / "song.wav"
    song.write_bytes(b"RIFF")
    (env.vault / "KB" / "fake" / "profiles").mkdir(parents=True)
    (env.vault / "KB" / "fake" / "profiles" / "default.md").write_text("# default\n")

    result = env.runner.run(plan(fake_step(CheckedPathSkill(), path=str(song))), env.ctx())

    assert result.status == "done", result.errors
    assert f"step 1 done: checked {song}" in env.log.entries


# --- network hosts (task 044) ---------------------------------------------------------------------


def test_safety_step_hosts_must_match_the_skill(env: Env) -> None:
    ctx = env.ctx()
    edited = fake_step(FetchSkill(), network=["example.com", "evil.example.org"])
    missing = fake_step(FetchSkill())
    result = env.runner.run(plan(edited, missing), ctx)
    declared = list(FETCH_HOSTS)
    assert result.errors == [
        f"step 1 (fake.fetch): network mismatch: step says "
        f"{['example.com', 'evil.example.org']}, skill declares {declared}",
        f"step 2 (fake.fetch): network mismatch: step says [], skill declares {declared}",
    ]
    assert not ctx.output_dir.exists()


def test_hosts_on_a_skill_without_network_are_refused(env: Env) -> None:
    result = env.runner.run(
        plan(fake_step(WriteFileSkill(), network=["example.com"], name="a", text="")), env.ctx()
    )
    assert result.errors == [
        "step 1 (fake.write): network mismatch: step says ['example.com'], skill declares []"
    ]


def test_matching_hosts_run_and_reach_the_run_log(env: Env) -> None:
    result = env.runner.run(plan(fake_step(FetchSkill(), network=FETCH_HOSTS)), env.ctx())
    assert result.status == "done", result.errors
    assert env.log.steps[0].network == list(FETCH_HOSTS)
