"""Local runner: executes an approved plan under the core safety limits (specs/safety.md).

Before anything runs, every step is checked: the skill exists in an enabled module, the
step's risk and network hosts match the skill's, nothing is ``destructive``, the inputs
match the skill's schema, and the skill's own ``check`` (if it has one) accepts them;
``check`` runs here, in the parent, like the other checks. Then the steps run in order in a
spawned child process at lower priority (``nice``), inside one path jail. The parent writes
the run log from the child's messages and kills the child on timeout. One run at a time.
Not replaceable by modules.
"""

import logging
import multiprocessing
import os
import signal
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ValidationError

from claudechestra.checks import ReadOnlyKnowledge, StepCheckContext, run_check
from claudechestra.interfaces import (
    KnowledgeBase,
    RunContext,
    RunLog,
    Skill,
    SkillLookup,
)
from claudechestra.models import CommandRecord, Plan, RunResult, SkillResult, Step
from claudechestra.runner.commands import CommandHelper
from claudechestra.runner.context import ScopedKnowledgeBase, StepContext
from claudechestra.runner.jail import JailedFiles, PathJail, vault_overlaps

_KILL_GRACE_S = 5.0
_COMMAND_GRACE_S = 2.0
"""Commands time out this long before the run does, so the helper kills tools first."""


class RunnerBusyError(RuntimeError):
    """A run was started while another one is in progress."""


class TrackedKnowledgeBase(KnowledgeBase, Protocol):
    """A KB that records what it wrote (``MarkdownKnowledgeBase``), for committing."""

    def touched_paths(self) -> list[str]:
        """Vault-relative paths written so far."""
        ...


# Messages from the run process to the parent, in order.


@dataclass(frozen=True)
class StepStarted:
    index: int


@dataclass(frozen=True)
class LogLine:
    text: str


@dataclass(frozen=True)
class CommandRan:
    record: CommandRecord


@dataclass(frozen=True)
class StepDone:
    index: int
    result: SkillResult


@dataclass(frozen=True)
class StepFailed:
    index: int
    error: str


@dataclass(frozen=True)
class Finished:
    kb_touched: tuple[str, ...]


Message = StepStarted | LogLine | CommandRan | StepDone | StepFailed | Finished


@dataclass(frozen=True)
class _ChildStep:
    index: int
    skill: Skill
    settings: BaseModel
    inputs: BaseModel
    module_id: str


@dataclass(frozen=True)
class _ChildJob:
    """Everything the run process gets: no config, no secrets, no vault path."""

    steps: tuple[_ChildStep, ...]
    read_roots: tuple[Path, ...]
    output_dir: Path
    kb: TrackedKnowledgeBase
    niceness: int
    timeout_s: float = 1800


class LocalRunner:
    """The Phase 1 ``Runner``."""

    def __init__(
        self,
        *,
        skills: SkillLookup,
        read_roots: Sequence[Path],
        vault: Path,
        kb: TrackedKnowledgeBase,
        run_log_factory: Callable[[RunContext], RunLog],
        timeout_s: float = 1800,
        niceness: int = 10,
    ) -> None:
        if overlapping := vault_overlaps(read_roots, vault):
            raise ValueError(
                f"read root {overlapping[0]} overlaps the vault {vault}; "
                "the vault is never a read root"
            )
        self._skills = skills
        self._read_roots = tuple(Path(r) for r in read_roots)
        self._kb = kb
        self._run_log_factory = run_log_factory
        self._timeout_s = timeout_s
        self._niceness = niceness
        self._lock = threading.Lock()
        self._touched: set[str] = set()

    def touched_paths(self) -> list[str]:
        """Vault-relative KB paths written by skills in runs so far, sorted, for committing."""
        return sorted(self._touched)

    def reset_touched(self) -> None:
        """Forget the KB paths reported so far (after they were committed)."""
        self._touched.clear()

    def run(self, plan: Plan, ctx: RunContext) -> RunResult:
        if not self._lock.acquire(blocking=False):
            raise RunnerBusyError("another run is in progress")
        try:
            return self._run(plan, ctx)
        finally:
            self._lock.release()

    def _run(self, plan: Plan, ctx: RunContext) -> RunResult:
        log = self._run_log_factory(ctx)
        log.begin(plan, ctx)
        steps, errors = self._preflight(plan)
        if not errors:
            try:
                ctx.output_dir.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                errors = [f"output dir already exists: {ctx.output_dir}"]
        outputs: list[str] = []
        if errors:
            for error in errors:
                log.line(error)
        else:
            job = _ChildJob(
                steps=tuple(steps),
                read_roots=self._read_roots,
                output_dir=ctx.output_dir,
                kb=self._kb,
                niceness=self._niceness,
                timeout_s=self._timeout_s,
            )
            outputs, errors = self._supervise(job, plan, log)
        result = RunResult(
            status="failed" if errors else "done",
            outputs=outputs,
            errors=errors,
            log_path=log.path,
        )
        log.finish(result)
        return result

    def _preflight(self, plan: Plan) -> tuple[list[_ChildStep], list[str]]:
        steps: list[_ChildStep] = []
        errors: list[str] = []
        for index, step in enumerate(plan.steps):
            label = _label(index, step)
            try:
                skill = self._skills.get(step.skill)
                settings = self._skills.settings_for(step.skill)
                network = list(self._skills.network_for(step.skill))
            except KeyError:
                errors.append(f"{label}: unknown, disabled or unavailable skill")
                continue
            if "destructive" in (step.risk, skill.risk):
                errors.append(f"{label}: destructive steps are refused")
                continue
            if step.risk != skill.risk:
                errors.append(
                    f"{label}: risk mismatch: step says {step.risk!r}, "
                    f"skill declares {skill.risk!r}"
                )
                continue
            if step.network != network:
                errors.append(
                    f"{label}: network mismatch: step says {step.network}, skill declares {network}"
                )
                continue
            try:
                inputs = skill.inputs.model_validate(step.inputs)
            except ValidationError as e:
                errors.append(f"{label}: invalid inputs: {_summarise(e)}")
                continue
            check_ctx = StepCheckContext(settings, ReadOnlyKnowledge(self._kb), self._read_roots)
            if (refusal := run_check(skill, inputs, check_ctx)) is not None:
                errors.append(f"{label}: {refusal}")
                continue
            module_id = skill.name.split(".", 1)[0]
            steps.append(_ChildStep(index, skill, settings, inputs, module_id))
        return steps, errors

    def _supervise(self, job: _ChildJob, plan: Plan, log: RunLog) -> tuple[list[str], list[str]]:
        mp = multiprocessing.get_context("spawn")
        receiver, sender = mp.Pipe(duplex=False)
        process = mp.Process(target=_child_main, args=(job, sender), daemon=True)
        try:
            process.start()
        except Exception as e:
            receiver.close()
            sender.close()
            return [], [f"could not start the run process: {type(e).__name__}: {e}"]
        sender.close()  # the child holds the only write end, so EOF means it is gone

        outputs: list[str] = []
        errors: list[str] = []
        current: int | None = None
        finished = False
        deadline = time.monotonic() + self._timeout_s
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not receiver.poll(remaining):
                    _stop(process)
                    errors.append(_with_step(_timeout_message(self._timeout_s), plan, current))
                    break
                try:
                    message = receiver.recv()
                except EOFError:
                    break
                match message:
                    case StepStarted(index):
                        current = index
                        log.step(index, plan.steps[index])
                    case LogLine(text):
                        log.line(text)
                    case CommandRan(record):
                        log.command(record)
                    case StepDone(index, result):
                        outputs.extend(result.outputs)
                        log.line(f"step {index + 1} done: {result.message}")
                    case StepFailed(index, error):
                        errors.append(f"{_label(index, plan.steps[index])}: {error}")
                        log.line(errors[-1])
                    case Finished(kb_touched):
                        self._touched.update(kb_touched)
                        finished = True
                        break
        finally:
            receiver.close()
            process.join(_KILL_GRACE_S)
            _stop(process)
        if not finished and not errors:
            error = f"run process exited with code {process.exitcode}"
            errors.append(_with_step(error, plan, current))
            log.line(errors[-1])
        return outputs, errors


def _child_main(job: _ChildJob, conn: Connection) -> None:  # pragma: no cover - runs in child
    os.nice(job.niceness)
    try:
        _execute(job, conn.send, on_commands=_kill_tools_on_sigterm)
    finally:
        conn.close()


def _kill_tools_on_sigterm(commands: CommandHelper) -> None:  # pragma: no cover - child only
    """When the parent terminates the run, take the running tool (and its children) down too."""

    def handler(signum: int, frame: object) -> None:
        commands.kill_active()
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, handler)


def _execute(
    job: _ChildJob,
    send: Callable[[Message], None],
    *,
    on_commands: Callable[[CommandHelper], None] = lambda _: None,
) -> None:
    """The run process's work: run the steps in order, stop at the first failure."""
    jail = PathJail(job.read_roots, job.output_dir)
    files = JailedFiles(jail)
    deadline = time.monotonic() + job.timeout_s - _COMMAND_GRACE_S
    commands = CommandHelper(jail, _SendCommandLog(send), deadline)
    on_commands(commands)
    log = logging.Logger("claudechestra.run")
    log.setLevel(logging.INFO)
    log.addHandler(_SendHandler(send))
    for step in job.steps:
        send(StepStarted(step.index))
        ctx = StepContext(
            settings=step.settings,
            files=files,
            kb=ScopedKnowledgeBase(job.kb, step.module_id),
            log=log,
            commands=commands,
        )
        try:
            result = step.skill.run(ctx, step.inputs)
        except Exception as e:
            send(StepFailed(step.index, f"{type(e).__name__}: {e}"))
            break
        send(StepDone(step.index, result))
    send(Finished(tuple(job.kb.touched_paths())))


class _SendCommandLog:
    """The helper's ``CommandLog`` in the run process: forwards entries to the parent."""

    def __init__(self, send: Callable[[Message], None]) -> None:
        self._send = send

    def command(self, record: CommandRecord) -> None:
        self._send(CommandRan(record))

    def line(self, text: str) -> None:
        self._send(LogLine(text))


class _SendHandler(logging.Handler):
    """Forwards a skill's log records to the parent, which writes them to the run log."""

    def __init__(self, send: Callable[[Message], None]) -> None:
        super().__init__()
        self._send = send

    def emit(self, record: logging.LogRecord) -> None:
        self._send(LogLine(self.format(record)))


def _stop(process: multiprocessing.process.BaseProcess) -> None:
    if process.is_alive():
        process.terminate()
        process.join(_KILL_GRACE_S)
    if process.is_alive():  # pragma: no cover - only if the child ignores SIGTERM
        process.kill()
        process.join()


def _label(index: int, step: Step) -> str:
    return f"step {index + 1} ({step.skill})"


def _with_step(error: str, plan: Plan, current: int | None) -> str:
    if current is None:
        return error
    return f"{error} during {_label(current, plan.steps[current])}"


def _timeout_message(timeout_s: float) -> str:
    if timeout_s >= 60:
        return f"timeout after {timeout_s / 60:g} min"
    return f"timeout after {timeout_s:g} s"


def _summarise(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['msg']}" for e in error.errors()
    )
