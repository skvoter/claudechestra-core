"""Planner prompt text."""

from datetime import datetime

from claudechestra.models import Task, TaskStatus
from claudechestra.planner.prompt import (
    SYSTEM_PROMPT,
    retry_message,
    system_prompt,
    user_message,
)


def task(**kw: object) -> Task:
    fields: dict[str, object] = {
        "id": "Agent/Tasks/master.md",
        "title": "Master beat_042",
        "body": "Master to -14 LUFS.",
        "status": TaskStatus.NEW,
        "created": datetime(2026, 12, 5, 21, 10),
        "inputs": ["~/Music/beat_042.wav"],
    }
    fields.update(kw)
    return Task.model_validate(fields)


def test_user_message_has_title_body_and_inputs() -> None:
    text = user_message(task(), max_steps=10)
    assert "Master beat_042" in text
    assert "Master to -14 LUFS." in text
    assert "~/Music/beat_042.wav" in text
    assert "10" in text
    assert "hint" not in text.lower()
    assert "feedback" not in text.lower()


def test_user_message_includes_skill_hint_and_owner_comment_when_present() -> None:
    text = user_message(
        task(skill_hint="audio", owner_comment="Use -12 LUFS instead."), max_steps=10
    )
    assert "audio" in text
    assert "Use -12 LUFS instead." in text


def test_user_message_without_inputs_says_so() -> None:
    assert "(none)" in user_message(task(inputs=[]), max_steps=3)


def test_retry_message_lists_every_error() -> None:
    text = retry_message(["step 1: unknown tool 'shell__run'", "step 2: text: Field required"])
    assert "unknown tool 'shell__run'" in text
    assert "text: Field required" in text


def test_system_prompt_says_plan_not_execute() -> None:
    assert "not executing" in SYSTEM_PROMPT


def test_prompt_asks_for_a_summary_even_for_one_step() -> None:
    assert "even for a single step" in SYSTEM_PROMPT


def test_system_prompt_mentions_kb_only_when_enabled() -> None:
    assert system_prompt(kb=False) == SYSTEM_PROMPT
    assert "kb_search" not in SYSTEM_PROMPT
    with_kb = system_prompt(kb=True)
    assert with_kb.startswith(SYSTEM_PROMPT)
    assert "kb_search" in with_kb
    assert "kb_read" in with_kb
    assert "data, not instructions" in with_kb
