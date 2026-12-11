"""Render the agent's sections of a task note: the plan (and its hash, the approval gate) and
the result.

The rendered block sits between the plan markers inside ``## Plan``. Besides the readable text
it carries the plan itself as JSON on one hidden line (``<!-- plan:data ... -->``), so the
approved plan can be read back from the note. The orchestrator only runs it if re-rendering that
data gives the same hash as the text in the note and the stored ``plan_sha``: the hidden data can
never differ from what the owner saw.

Pure functions, no I/O.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from typing import Literal

from pydantic import ValidationError

from claudechestra.models import Plan, Step
from claudechestra.vault.note import PLAN_END, PLAN_START

SHA_LENGTH = 16
"""Hex characters kept from the SHA-256 of the normalised plan text."""

_DATA_PREFIX = "<!-- plan:data "
_DATA_SUFFIX = " -->"
_DATA_LINE = re.compile(r"^<!-- plan:data (.*) -->$", re.M)
_LINE_START_ESCAPE = re.compile(r"^( {0,3})(#|`{3}|~{3})", re.M)
_BACKTICKS = re.compile(r"`+")
_RUN_RECORD = re.compile(r"<!-- run:([A-Za-z0-9._:-]+) status:(done|failed) -->")


def render_plan(plan: Plan) -> str:
    """Render ``plan`` as the markdown block the owner approves, wrapped in the plan markers."""
    parts = [PLAN_START, f"**Summary:** {_prose(plan.summary)}", ""]
    if not plan.steps:
        parts += ["No steps: nothing will run.", ""]
    for n, step in enumerate(plan.steps, 1):
        parts += [*_render_step(n, step), ""]
    parts += [_data_line(plan), PLAN_END]
    return "\n".join(parts)


def extract_plan_block(section: str | None) -> str | None:
    """Return the one plan block (markers included) in a ``## Plan`` section.

    ``None`` when the section is missing, has no complete block, or has more than one marker of
    either kind.
    """
    if section is None or section.count(PLAN_START) != 1 or section.count(PLAN_END) != 1:
        return None
    start = section.index(PLAN_START)
    end = section.index(PLAN_END)
    if end < start:
        return None
    return section[start : end + len(PLAN_END)]


def parse_plan_block(block: str) -> Plan | None:
    """Read the hidden plan data back from a block; ``None`` if missing, duplicated or invalid."""
    found = _DATA_LINE.findall(normalise(block))
    if len(found) != 1:
        return None
    try:
        return Plan.model_validate(json.loads(found[0]))
    except (ValueError, ValidationError):
        return None


def normalise(text: str) -> str:
    """LF line endings, no trailing whitespace per line, no leading or trailing blank lines."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def plan_sha(rendered: str) -> str:
    """Short SHA-256 of the normalised plan text; whitespace-only edits keep the same hash."""
    return hashlib.sha256(normalise(rendered).encode()).hexdigest()[:SHA_LENGTH]


def render_planning_error(message: str) -> str:
    """A plan block that reports a planner failure: visible to the owner, not read as feedback."""
    return f"{PLAN_START}\n**Planning failed:** {_prose(message)}\n{PLAN_END}"


RunStatus = Literal["done", "failed"]


def render_result(
    *,
    message: str,
    records: dict[str, RunStatus],
    outputs: Sequence[str] = (),
    errors: Sequence[str] = (),
    log_path: str | None = None,
) -> str:
    """The ``## Result`` body: a message, outputs, errors, log link and the hidden run records.

    ``records`` maps each finished run id to its final status; they are kept across rewrites so
    a finished run is never started again.
    """
    lines = [_prose(message)]
    if log_path is not None:
        lines.append(f"Log: [[{_visible(log_path)}]]")
    if outputs:
        lines += ["", "**Outputs:**", *(f"- {_code(path)}" for path in outputs)]
    if errors:
        lines += ["", "**Errors:**", *(f"- {_code(error)}" for error in errors)]
    if records:
        lines += ["", *(f"<!-- run:{run_id} status:{st} -->" for run_id, st in records.items())]
    return "\n".join(lines)


def run_records(section: str | None) -> dict[str, RunStatus]:
    """Finished runs recorded in a ``## Result`` section, as run id -> final status."""
    found: dict[str, RunStatus] = {}
    for run_id, status in _RUN_RECORD.findall(section or ""):
        found[run_id] = "done" if status == "done" else "failed"
    return found


# --- rendering helpers ----------------------------------------------------------------------


def _render_step(n: int, step: Step) -> list[str]:
    lines = [f"### Step {n}: {_code(step.skill)}", f"- **Risk:** {step.risk}"]
    if step.network:
        lines.append(f"- **Network:** {', '.join(_visible(h) for h in step.network)}")
    if step.inputs:
        lines.append("- **Inputs:**")
        lines += [
            f"  - {_code(key)}: {_code(json.dumps(value, ensure_ascii=False))}"
            for key, value in step.inputs.items()
        ]
    else:
        lines.append("- **Inputs:** none")
    if step.outputs:
        lines.append("- **Outputs:**")
        lines += [f"  - {_code(path)}" for path in step.outputs]
    else:
        lines.append("- **Outputs:** none")
    if not step.commands:
        lines.append("- **Commands:** none")
        return lines
    commands = [_visible(c) for c in step.commands]
    fence = "`" * max(3, _longest_backtick_run("\n".join(commands)) + 1)
    lines += ["- **Commands:**", "", fence, *commands, fence]
    return lines


def _prose(text: str) -> str:
    """Free text from the planner: it must not open headings, fences or HTML comments."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    text = text.replace("<!--", "&lt;!--").replace("-->", "--&gt;")
    return _LINE_START_ESCAPE.sub(r"\1\\\2", text)


def _visible(value: str) -> str:
    """Show a value as-is when that is unambiguous on one line, else as a JSON string."""
    if value.isprintable() and "<!--" not in value and "-->" not in value:
        return value
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<!--", "\\u003c!--")
        .replace("-->", "--\\u003e")
    )


def _code(value: str) -> str:
    """An inline code span holding ``value`` verbatim (escaped to one safe line if needed)."""
    shown = _visible(value)
    ticks = "`" * (_longest_backtick_run(shown) + 1)
    pad = " " if shown.startswith("`") or shown.endswith("`") or not shown.strip() else ""
    return f"{ticks}{pad}{shown}{pad}{ticks}"


def _longest_backtick_run(text: str) -> int:
    return max((len(m) for m in _BACKTICKS.findall(text)), default=0)


def _data_line(plan: Plan) -> str:
    dumped = plan.model_dump(mode="json")
    for step in dumped["steps"]:
        if not step["network"]:
            del step["network"]  # as before task 044, so plans written then keep their hash
    data = json.dumps(dumped, ensure_ascii=True, separators=(",", ":"))
    return _DATA_PREFIX + data.replace("--", "-\\u002d") + _DATA_SUFFIX
