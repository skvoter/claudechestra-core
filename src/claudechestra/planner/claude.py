"""The default `Planner`: Claude proposes steps through tool use; nothing is executed here.

One request carries the task and one tool per enabled skill. The response's ``tool_use``
blocks become steps, its text blocks the summary. With a `KnowledgeReader`, Claude may also
call the read-only ``kb_search``/``kb_read`` tools first: they are answered at once (at most
``MAX_KB_CALLS`` per attempt) and the conversation continues until Claude answers.
Each step is checked against its skill (known tool, valid inputs, the skill's own ``check``
if it has one, a preview that works); risk and network hosts always come from the skill.
An invalid answer gets one fresh retry with the errors appended, then `PlanningError`.
"""

import logging
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol, cast

import anthropic
from anthropic.types.beta import (
    BetaContentBlock,
    BetaMessage,
    BetaMessageParam,
    BetaToolParam,
    BetaToolUseBlock,
)
from pydantic import ValidationError

from claudechestra.checks import NO_NOTES, ReadOnlyKnowledge, StepCheckContext, run_check
from claudechestra.interfaces import CheckContext, KnowledgeReader, Skill, SkillLookup
from claudechestra.models import Plan, Step, Task
from claudechestra.planner.kb_tools import KB_TOOL_NAMES, KB_TOOLS, run_kb_tool
from claudechestra.planner.prompt import retry_message, system_prompt, user_message
from claudechestra.planner.tools import build_tools
from claudechestra.secrets import ANTHROPIC_API_KEY, SecretStore

log = logging.getLogger(__name__)

MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_KB_CALLS = 8
"""Note lookups answered per attempt; later ones get an error result telling Claude to answer."""
LOOKUP_GRACE = 2
"""Lookup-only requests allowed after the cap before the attempt counts as invalid."""
RUNAWAY_LOOKUPS = "kept looking up notes instead of answering"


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
        self,
        client: MessagesClient,
        model: str,
        output_root: Path,
        max_steps: int = 10,
        *,
        kb: KnowledgeReader | None = None,
        skills: SkillLookup | None = None,
        read_roots: Sequence[Path] = (),
    ) -> None:
        """``skills`` gives each skill's module settings for ``check``; without it no check runs.

        ``read_roots`` are the folders a check's ``exists`` may answer for.
        """
        self._client = client
        self._model = model
        self._output_root = output_root
        self._max_steps = max_steps
        self.kb = kb
        self.skills = skills
        self.read_roots = tuple(read_roots)

    def plan(self, task: Task, skills: Sequence[Skill], run_id: str) -> Plan:
        if not skills:
            raise PlanningError("no enabled skills: enable a module to plan tasks")
        try:
            tools, by_tool = build_tools(skills)
        except ValueError as e:
            raise PlanningError(str(e)) from e
        if self.kb is not None:
            tools = tools + KB_TOOLS
        output_dir = self._output_root / run_id
        prompt = user_message(task, self._max_steps)

        errors: list[str] = []
        for attempt in range(2):
            content = prompt if attempt == 0 else f"{prompt}\n\n{retry_message(errors)}"
            response = self._converse(tools, content)
            if response is None:
                errors = [RUNAWAY_LOOKUPS]
            else:
                steps, summary, errors = _read_answer(
                    response,
                    by_tool,
                    output_dir,
                    self._max_steps,
                    self._check_context,
                    self._network_for,
                )
                if not errors:
                    summary = summary or fallback_summary(steps)
                    return Plan(steps=steps, summary=summary, run_id=run_id)
            log.info("plan for %s invalid (attempt %d): %s", task.id, attempt + 1, errors)
        raise PlanningError("invalid plan after retry: " + "; ".join(errors))

    def _check_context(self, skill: Skill) -> CheckContext | None:
        if self.skills is None:
            return None
        return StepCheckContext(
            settings=self.skills.settings_for(skill.name),
            kb=ReadOnlyKnowledge(self.kb if self.kb is not None else NO_NOTES),
            read_roots=self.read_roots,
        )

    def _network_for(self, skill: Skill) -> list[str]:
        return [] if self.skills is None else list(self.skills.network_for(skill.name))

    def _converse(self, tools: list[BetaToolParam], content: str) -> BetaMessage | None:
        """Send the request, answering KB lookups until Claude answers (``None``: it never does)."""
        messages: list[BetaMessageParam] = [{"role": "user", "content": content}]
        kb_calls = rounds_over_cap = 0
        while True:
            response = self._send(tools, messages, kb_calls)
            lookups: list[BetaToolUseBlock] = []
            answer: list[BetaContentBlock] = []
            for block in response.content:
                if isinstance(block, BetaToolUseBlock) and block.name in KB_TOOL_NAMES:
                    lookups.append(block)
                else:
                    answer.append(block)
            if self.kb is None or not lookups or any(b.type == "tool_use" for b in answer):
                if lookups:
                    log.info("ignoring %d note lookups in the planner's answer", len(lookups))
                return response.model_copy(update={"content": answer})
            if kb_calls >= MAX_KB_CALLS:
                rounds_over_cap += 1
                if rounds_over_cap > LOOKUP_GRACE:
                    return None
            results: list[dict[str, object]] = []
            for call in lookups:
                if kb_calls >= MAX_KB_CALLS:
                    result, is_error = "lookup limit reached; answer now with your plan", True
                else:
                    kb_calls += 1
                    result, is_error = run_kb_tool(self.kb, call.name, call.input)
                    log.debug("planner %s %s -> error=%s", call.name, call.input, is_error)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": result,
                        "is_error": is_error,
                    }
                )
            assistant = [b.model_dump(mode="json", exclude_none=True) for b in response.content]
            messages = [
                *messages,
                cast(BetaMessageParam, {"role": "assistant", "content": assistant}),
                cast(BetaMessageParam, {"role": "user", "content": results}),
            ]

    def _send(
        self, tools: list[BetaToolParam], messages: list[BetaMessageParam], kb_calls: int
    ) -> BetaMessage:
        try:
            response = self._client.create(
                model=self._model,
                max_tokens=MAX_TOKENS,
                system=system_prompt(kb=self.kb is not None),
                tools=tools,
                messages=messages,
            )
        except anthropic.APIError as e:
            raise PlanningError(f"Claude API error: {type(e).__name__}: {e}") from e
        log.info(
            "planner request: model=%s served_by=%s tools=%d kb_calls=%d stop_reason=%s "
            "input_tokens=%d output_tokens=%d",
            self._model,
            response.model,
            len(tools),
            kb_calls,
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
    response: BetaMessage,
    by_tool: dict[str, Skill],
    output_dir: Path,
    max_steps: int,
    check_context: Callable[[Skill], CheckContext | None] = lambda _: None,
    network_for: Callable[[Skill], list[str]] = lambda _: [],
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
        ctx = check_context(skill)
        if ctx is not None and (refusal := run_check(skill, inputs, ctx)) is not None:
            errors.append(f"{where}: {refusal}")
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
                network=network_for(skill),
            )
        )
    return steps, summary, errors


def make_claude_planner(
    secrets: SecretStore,
    model: str,
    output_root: Path,
    *,
    kb: KnowledgeReader | None = None,
    skills: SkillLookup | None = None,
    read_roots: Sequence[Path] = (),
) -> ClaudePlanner:
    """The planner the daemon uses; the API key comes from the Keychain only."""
    key = secrets.get(ANTHROPIC_API_KEY)
    if not key:
        raise PlanningError(
            f"no Anthropic API key: store it in the macOS Keychain "
            f"(service 'claudechestra', account '{ANTHROPIC_API_KEY}')"
        )
    client = AnthropicMessages(anthropic.Anthropic(api_key=key))
    return ClaudePlanner(client, model, output_root, kb=kb, skills=skills, read_roots=read_roots)
