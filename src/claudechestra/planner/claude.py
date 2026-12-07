"""The default `Planner`: Claude proposes steps through tool use; nothing is executed here.

One request carries the task and one tool per enabled skill. The response's ``tool_use``
blocks become steps, its text blocks the summary. Each step is checked against its skill
(known tool, valid inputs, a preview that works); risk always comes from the skill. An
invalid answer gets one fresh retry with the errors appended, then `PlanningError`.
"""

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

import anthropic
from anthropic.types.beta import BetaMessage, BetaMessageParam, BetaToolParam
from pydantic import ValidationError

from claudechestra.interfaces import Skill
from claudechestra.models import Plan, Step, Task
from claudechestra.planner.prompt import SYSTEM_PROMPT, retry_message, user_message
from claudechestra.planner.tools import build_tools
from claudechestra.secrets import ANTHROPIC_API_KEY, SecretStore

log = logging.getLogger(__name__)

MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class PlanningError(Exception):
    """Claude could not produce a valid plan, or could not be reached."""


class MessagesClient(Protocol):
    """The one Messages API call the planner makes; the network boundary."""

    def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        tools: list[BetaToolParam],
        messages: list[BetaMessageParam],
    ) -> BetaMessage: ...


class AnthropicMessages:
    """`MessagesClient` over the Anthropic SDK.

    ``tool_choice`` is ``auto`` (forced tool use is rejected by current models). A refusal is
    retried server-side on Anthropic's recommended fallback model (``fallbacks="default"``);
    on models without a fallback the refusal simply stands.
    """

    def __init__(self, client: anthropic.Anthropic) -> None:
        self._client = client

    def create(
        self,
        *,
        model: str,
        max_tokens: int,
        system: str,
        tools: list[BetaToolParam],
        messages: list[BetaMessageParam],
    ) -> BetaMessage:
        return self._client.beta.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            tool_choice={"type": "auto"},
            messages=messages,
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )


class ClaudePlanner:
    def __init__(
        self, client: MessagesClient, model: str, output_root: Path, max_steps: int = 10
    ) -> None:
        self._client = client
        self._model = model
        self._output_root = output_root
        self._max_steps = max_steps

    def plan(self, task: Task, skills: Sequence[Skill], run_id: str) -> Plan:
        if not skills:
            raise PlanningError("no enabled skills: enable a module to plan tasks")
        try:
            tools, by_tool = build_tools(skills)
        except ValueError as e:
            raise PlanningError(str(e)) from e
        output_dir = self._output_root / run_id
        prompt = user_message(task, self._max_steps)

        errors: list[str] = []
        for attempt in range(2):
            content = prompt if attempt == 0 else f"{prompt}\n\n{retry_message(errors)}"
            response = self._send(tools, content)
            steps, summary, errors = _read_answer(response, by_tool, output_dir, self._max_steps)
            if not errors:
                return Plan(steps=steps, summary=summary or fallback_summary(steps), run_id=run_id)
            log.info("plan for %s invalid (attempt %d): %s", task.id, attempt + 1, errors)
        raise PlanningError("invalid plan after retry: " + "; ".join(errors))

    def _send(self, tools: list[BetaToolParam], content: str) -> BetaMessage:
        try:
            response = self._client.create(
                model=self._model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=tools,
                messages=[{"role": "user", "content": content}],
            )
        except anthropic.APIError as e:
            raise PlanningError(f"Claude API error: {type(e).__name__}: {e}") from e
        log.info(
            "planner request: model=%s served_by=%s tools=%d stop_reason=%s "
            "input_tokens=%d output_tokens=%d",
            self._model,
            response.model,
            len(tools),
            response.stop_reason,
            response.usage.input_tokens,
            response.usage.output_tokens,
        )
        if response.stop_reason == "refusal":
            category = response.stop_details.category if response.stop_details else None
            raise PlanningError(f"Claude declined to plan this task (category: {category})")
        if response.stop_reason == "max_tokens":
            raise PlanningError("Claude's answer was cut off (max_tokens)")
        return response


def fallback_summary(steps: Sequence[Step]) -> str:
    """A summary from the skill names, for an answer with steps but no text (never empty)."""
    return (
        f"{len(steps)} step{'' if len(steps) == 1 else 's'}: {', '.join(s.skill for s in steps)}."
    )


def _read_answer(
    response: BetaMessage, by_tool: dict[str, Skill], output_dir: Path, max_steps: int
) -> tuple[list[Step], str, list[str]]:
    """Steps, summary and validation errors (empty when the answer is a valid plan)."""
    summary = "\n\n".join(b.text.strip() for b in response.content if b.type == "text").strip()
    calls = [b for b in response.content if b.type == "tool_use"]
    errors: list[str] = []
    steps: list[Step] = []
    if not calls and not summary:
        errors.append("the answer has no steps and no explanation")
    if len(calls) > max_steps:
        errors.append(f"the plan has {len(calls)} steps, at most {max_steps} are allowed")
    for n, call in enumerate(calls, 1):
        skill = by_tool.get(call.name)
        if skill is None:
            errors.append(f"step {n}: unknown tool {call.name!r}")
            continue
        where = f"step {n} ({skill.name})"
        try:
            inputs = skill.inputs.model_validate(call.input)
        except ValidationError as e:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in err['loc']) or 'input'}: {err['msg']}"
                for err in e.errors()
            )
            errors.append(f"{where}: invalid inputs: {problems}")
            continue
        try:
            preview = skill.preview(inputs, output_dir)
        except Exception as e:
            errors.append(f"{where}: preview failed: {type(e).__name__}: {e}")
            continue
        steps.append(
            Step(
                skill=skill.name,
                inputs=inputs.model_dump(mode="json"),
                outputs=preview.outputs,
                commands=preview.commands,
                risk=skill.risk,
            )
        )
    return steps, summary, errors


def make_claude_planner(secrets: SecretStore, model: str, output_root: Path) -> ClaudePlanner:
    """The planner the daemon uses; the API key comes from the Keychain only."""
    key = secrets.get(ANTHROPIC_API_KEY)
    if not key:
        raise PlanningError(
            f"no Anthropic API key: store it in the macOS Keychain "
            f"(service 'claudechestra', account '{ANTHROPIC_API_KEY}')"
        )
    return ClaudePlanner(AnthropicMessages(anthropic.Anthropic(api_key=key)), model, output_root)
