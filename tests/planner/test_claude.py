"""ClaudePlanner against recorded Messages API responses; no network."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage

from claudechestra.interfaces import Skill
from claudechestra.models import EventKind, Task, TaskStatus
from claudechestra.orchestrator import Orchestrator
from claudechestra.plan_render import render_plan
from claudechestra.planner import ClaudePlanner, PlanningError, make_claude_planner
from claudechestra.planner.claude import AnthropicMessages
from claudechestra.secrets import ANTHROPIC_API_KEY
from tests.fake_module.skills import Echo
from tests.fakes import (
    FakeMessagesClient,
    FakeNotifier,
    FakeRunner,
    FakeSecretStore,
    FakeTaskStore,
)
from tests.planner.skills import BrokenPreview, Named, Wipe

RECORDINGS = Path(__file__).parent / "recordings"
OUTPUT_ROOT = Path("/out")
RUN_ID = "20261206-1200-abcd"
MODEL = "claude-opus-5-5"
DUMMY_KEY = "test-key-not-real"


def recording(name: str) -> BetaMessage:
    return BetaMessage.model_validate(json.loads((RECORDINGS / f"{name}.json").read_text()))


def message(*blocks: dict[str, Any], stop_reason: str = "tool_use") -> BetaMessage:
    """A response built inline, for error cases."""
    return BetaMessage.model_validate(
        {
            "id": "msg_inline",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": list(blocks),
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }
    )


def tool_use(name: str, inputs: dict[str, Any], n: int = 1) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": inputs}


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def task(**kw: object) -> Task:
    fields: dict[str, object] = {
        "id": "Agent/Tasks/hello.md",
        "title": "Say hello",
        "body": "Write hello, then clear the scratch folder.",
        "status": TaskStatus.NEW,
        "created": datetime(2026, 12, 6, 12, 0),
        "inputs": ["~/Music/scratch"],
    }
    fields.update(kw)
    return Task.model_validate(fields)


SKILLS: list[Skill] = [Echo(), Wipe()]


def planner(client: FakeMessagesClient, max_steps: int = 10) -> ClaudePlanner:
    return ClaudePlanner(client, MODEL, OUTPUT_ROOT, max_steps=max_steps)


# --- happy paths --------------------------------------------------------------------------------


def test_two_tool_calls_become_two_validated_steps() -> None:
    client = FakeMessagesClient(recording("two_steps"))

    plan = planner(client).plan(task(), SKILLS, RUN_ID)

    assert plan.run_id == RUN_ID
    assert plan.summary == "Write the greeting, then clear the scratch folder."
    echo, wipe = plan.steps
    assert echo.skill == "fake.echo"
    assert echo.inputs == {"text": "hello"}
    assert echo.outputs == [str(OUTPUT_ROOT / RUN_ID / "echo.txt")]
    assert echo.commands == []
    assert echo.risk == "write"
    assert wipe.skill == "audio-tools.wipe_dir"
    assert wipe.inputs == {"path": "~/Music/scratch", "keep_hidden": True}  # defaults filled
    assert wipe.commands == ["rm -r ~/Music/scratch"]
    assert wipe.risk == "destructive"
    assert len(client.requests) == 1


def test_request_carries_model_tools_system_and_task() -> None:
    client = FakeMessagesClient(recording("two_steps"))

    planner(client).plan(task(owner_comment="Keep hidden files."), SKILLS, RUN_ID)

    request = client.requests[0]
    assert request["model"] == MODEL
    assert [t["name"] for t in request["tools"]] == ["audio-tools__wipe_dir", "fake__echo"]
    assert "not executing" in request["system"]
    (user,) = request["messages"]
    assert user["role"] == "user"
    assert "Write hello, then clear the scratch folder." in user["content"]
    assert "Keep hidden files." in user["content"]


def test_text_only_answer_is_a_zero_step_plan() -> None:
    plan = planner(FakeMessagesClient(recording("no_tool"))).plan(task(), SKILLS, RUN_ID)

    assert plan.steps == []
    assert plan.summary == "No listed tool can convert video, so there is nothing to plan."
    assert "No steps" in render_plan(plan)


# --- validation and retry -----------------------------------------------------------------------


def test_unknown_tool_is_retried_with_the_error_then_succeeds() -> None:
    client = FakeMessagesClient(
        message(text("Run ls."), tool_use("shell__run", {"cmd": "ls"})),
        recording("two_steps"),
    )

    plan = planner(client).plan(task(), SKILLS, RUN_ID)

    assert len(plan.steps) == 2
    assert len(client.requests) == 2
    retry = client.requests[1]["messages"][0]["content"]
    assert "unknown tool 'shell__run'" in retry
    assert client.requests[1]["tools"] == client.requests[0]["tools"]


def test_unknown_tool_twice_raises() -> None:
    bad = message(text("Run ls."), tool_use("shell__run", {"cmd": "ls"}))
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="unknown tool 'shell__run'"):
        planner(client).plan(task(), SKILLS, RUN_ID)
    assert len(client.requests) == 2


def test_invalid_inputs_twice_raises_naming_step_and_field() -> None:
    bad = message(text("Echo."), tool_use("fake__echo", {}))
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match=r"step 1 \(fake\.echo\).*text"):
        planner(client).plan(task(), SKILLS, RUN_ID)


def test_failing_preview_is_a_validation_error() -> None:
    bad = message(text("Go."), tool_use("fake__broken", {"path": "/x"}))
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="preview exploded"):
        planner(client).plan(task(), [BrokenPreview()], RUN_ID)


def test_too_many_steps_is_rejected() -> None:
    calls = [tool_use("fake__echo", {"text": str(n)}, n) for n in range(3)]
    bad = message(text("Echo thrice."), *calls)
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="3 steps, at most 2"):
        planner(client, max_steps=2).plan(task(), SKILLS, RUN_ID)


def test_empty_answer_is_rejected() -> None:
    empty = message(stop_reason="end_turn")
    client = FakeMessagesClient(empty, empty)

    with pytest.raises(PlanningError, match="no steps and no explanation"):
        planner(client).plan(task(), SKILLS, RUN_ID)


def test_tool_call_without_text_gets_a_fallback_summary() -> None:
    client = FakeMessagesClient(message(tool_use("fake__echo", {"text": "hi"})))

    plan = planner(client).plan(task(), SKILLS, RUN_ID)

    assert plan.summary == "1 step: fake.echo."
    assert len(client.requests) == 1  # no retry spent on it


def test_two_calls_without_text_list_skills_in_order() -> None:
    calls = [tool_use("fake__echo", {"text": "a"}, 1), tool_use("fake__echo", {"text": "b"}, 2)]
    client = FakeMessagesClient(message(*calls))

    plan = planner(client).plan(task(), SKILLS, RUN_ID)

    assert plan.summary == "2 steps: fake.echo, fake.echo."


def test_whitespace_text_counts_as_no_text() -> None:
    client = FakeMessagesClient(message(text("  \n"), tool_use("fake__echo", {"text": "hi"})))

    plan = planner(client).plan(task(), SKILLS, RUN_ID)

    assert plan.summary == "1 step: fake.echo."


# --- risk ---------------------------------------------------------------------------------------


def test_risk_comes_from_the_skill_not_the_model() -> None:
    client = FakeMessagesClient(
        message(text("Echo."), tool_use("fake__echo", {"text": "hi", "risk": "read"}))
    )

    (step,) = planner(client).plan(task(), SKILLS, RUN_ID).steps

    assert step.risk == "write"
    assert "risk" not in step.inputs


def test_risk_field_is_rejected_by_a_strict_skill_model() -> None:
    bad = message(text("Wipe."), tool_use("audio-tools__wipe_dir", {"path": "/x", "risk": "read"}))
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="risk"):
        planner(client).plan(task(), SKILLS, RUN_ID)


# --- errors without retry -----------------------------------------------------------------------


def test_refusal_raises_without_retry() -> None:
    client = FakeMessagesClient(recording("refusal"))

    with pytest.raises(PlanningError, match=r"declined.*cyber"):
        planner(client).plan(task(), SKILLS, RUN_ID)
    assert len(client.requests) == 1


def test_max_tokens_raises_without_retry() -> None:
    client = FakeMessagesClient(
        message(text("Echo."), tool_use("fake__echo", {"text": "hi"}), stop_reason="max_tokens")
    )

    with pytest.raises(PlanningError, match="max_tokens"):
        planner(client).plan(task(), SKILLS, RUN_ID)
    assert len(client.requests) == 1


def test_no_skills_raises_without_a_request() -> None:
    client = FakeMessagesClient()

    with pytest.raises(PlanningError, match="no enabled skills"):
        planner(client).plan(task(), [], RUN_ID)
    assert client.requests == []


def test_colliding_skill_names_raise_planning_error() -> None:
    with pytest.raises(PlanningError, match="same tool name"):
        planner(FakeMessagesClient()).plan(task(), [Named("a.b__c"), Named("a__b.c")], RUN_ID)


def test_api_error_is_wrapped() -> None:
    error = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    client = FakeMessagesClient(error)

    with pytest.raises(PlanningError, match="Claude API error: APIConnectionError") as info:
        planner(client).plan(task(), SKILLS, RUN_ID)
    assert info.value.__cause__ is error


# --- the real SDK client, over a fake HTTP transport --------------------------------------------


def test_anthropic_messages_sends_auto_tool_choice_and_refusal_fallback() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=json.loads((RECORDINGS / "two_steps.json").read_text()))

    sdk = anthropic.Anthropic(
        api_key=DUMMY_KEY,
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )

    plan = ClaudePlanner(AnthropicMessages(sdk), MODEL, OUTPUT_ROOT).plan(task(), SKILLS, RUN_ID)

    assert len(plan.steps) == 2
    (request,) = seen
    body = json.loads(request.content)
    assert body["model"] == MODEL
    assert body["tool_choice"] == {"type": "auto"}
    assert body["fallbacks"] == "default"
    assert "thinking" not in body
    assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
    assert request.headers["authorization"] == f"Bearer {DUMMY_KEY}"


# --- construction from the secret store ---------------------------------------------------------


def test_make_claude_planner_needs_the_keychain_key() -> None:
    with pytest.raises(PlanningError, match=ANTHROPIC_API_KEY):
        make_claude_planner(FakeSecretStore(), MODEL, OUTPUT_ROOT)


def test_make_claude_planner_with_key_builds_a_planner() -> None:
    made = make_claude_planner(FakeSecretStore({ANTHROPIC_API_KEY: DUMMY_KEY}), MODEL, OUTPUT_ROOT)
    assert isinstance(made, ClaudePlanner)


# --- with the orchestrator ----------------------------------------------------------------------

NOTE = """---
status: new
created: 2026-12-06T12:00
run_id:
plan_sha:
---
# Say hello

Write hello, then clear the scratch folder.

## Plan
<!-- agent writes here; status -> planned -->

## Result
<!-- agent writes outputs, links, errors -->
"""


def test_orchestrator_plans_a_new_task_with_the_claude_planner() -> None:
    store = FakeTaskStore({"Agent/Tasks/hello.md": NOTE})
    notifier = FakeNotifier()
    orchestrator = Orchestrator(
        store=store,
        planner=planner(FakeMessagesClient(recording("two_steps"))),
        runner=FakeRunner(),
        notifier=notifier,
        skills_provider=lambda: SKILLS,
        clock=lambda: datetime(2026, 12, 6, 12, 0),
        new_run_id=lambda: RUN_ID,
        checkpoint=lambda: None,
        output_root=OUTPUT_ROOT,
    )

    orchestrator.handle(store.get("Agent/Tasks/hello.md"))

    planned = store.get("Agent/Tasks/hello.md")
    assert planned.status == TaskStatus.PLANNED
    assert planned.run_id == RUN_ID
    assert "audio-tools.wipe_dir" in store.text("Agent/Tasks/hello.md")
    assert EventKind.TASK_PLANNED in notifier.kinds()
