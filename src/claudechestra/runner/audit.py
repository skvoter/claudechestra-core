"""The run log: a markdown note at ``Agent/Logs/<run_id>.md`` (specs/safety.md Audit).

Header (task link, run id, start, plan summary), then per step its inputs, log lines and
each command as a fenced block with exit code and duration, then the result. Each entry is
appended and the file closed straight away, so a crash still leaves a readable log. The
home folder is written as ``~`` because the vault syncs to GitHub. Written by the runner's
parent process only.
"""

import json
import os
import re
import shlex
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from claudechestra.interfaces import RunContext
from claudechestra.models import CommandRecord, Plan, RunResult, Step

LOGS_DIR = "Agent/Logs"
_RUN_ID = re.compile(r"^[0-9A-Za-z_-]+$")
_TIME = "%Y-%m-%d %H:%M:%S"


class MarkdownRunLog:
    """Implements ``RunLog``; one instance per run."""

    def __init__(
        self,
        vault: Path,
        ctx: RunContext,
        *,
        now: Callable[[], datetime] = datetime.now,
        home: Path | None = None,
    ) -> None:
        if not _RUN_ID.match(ctx.run_id):
            raise ValueError(f"bad run id for a log note: {ctx.run_id!r}")
        self._path = f"{LOGS_DIR}/{ctx.run_id}.md"
        self._file = Path(vault) / self._path
        self._now = now
        self._home_re = _home_pattern(Path.home() if home is None else home)
        self._started = False
        self._last_was_line = False

    @property
    def path(self) -> str:
        return self._path

    def begin(self, plan: Plan, ctx: RunContext) -> None:
        self._file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        os.close(fd)
        self._started = True
        self._append(
            f"# Run {ctx.run_id}\n"
            "\n"
            f"- Task: [[{ctx.task_id}]]\n"
            f"- Started: {self._now():{_TIME}}\n"
            f"- Plan: {plan.summary}\n",
            separate=False,
        )

    def step(self, index: int, step: Step) -> None:
        inputs = json.dumps(step.inputs, ensure_ascii=False, sort_keys=True, default=str)
        hosts = f"Network: {', '.join(step.network)}\n\n" if step.network else ""
        self._append(f"## Step {index + 1}: {step.skill}\n\n{hosts}{_fenced('json', inputs)}")

    def line(self, text: str) -> None:
        bullet = "- " + "\n  ".join(text.splitlines() or [""]) + "\n"
        self._append(bullet, separate=not self._last_was_line)
        self._last_was_line = True

    def command(self, record: CommandRecord) -> None:
        shown = "$ " + shlex.join([record.tool, *record.argv])
        if record.timed_out:
            status = f"timed out after {record.duration_s:g} s (exit {record.exit_code})"
        else:
            status = f"exit {record.exit_code} · {record.duration_s:g} s"
        block = f"{_fenced('text', shown)}\n{status}\n"
        if record.output_tail:
            block += "\n" + _fenced("text", record.output_tail)
        self._append(block)

    def finish(self, result: RunResult) -> None:
        self._append(
            "## Result\n"
            "\n"
            f"- Status: {result.status}\n"
            f"- Outputs:{_sublist(result.outputs)}"
            f"- Errors:{_sublist(result.errors)}"
            f"- Ended: {self._now():{_TIME}}\n"
        )

    def _append(self, block: str, *, separate: bool = True) -> None:
        if not self._started:
            raise RuntimeError("run log written before begin()")
        text = ("\n" if separate else "") + block
        self._last_was_line = False  # ``line`` sets it again after appending
        with open(self._file, "a", encoding="utf-8") as f:
            f.write(self._home_re.sub("~", text) if self._home_re else text)


def _home_pattern(home: Path) -> re.Pattern[str] | None:
    text = str(home).rstrip("/")
    if not text:
        return None
    return re.compile(re.escape(text) + r"(?=[/\s'\"`]|$)", re.MULTILINE)


def _fenced(lang: str, content: str) -> str:
    longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{lang}\n{content}\n{fence}\n"


def _sublist(items: list[str]) -> str:
    if not items:
        return " none\n"
    return "\n" + "".join(f"  - {item}\n" for item in items)
