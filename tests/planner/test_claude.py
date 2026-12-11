"""ClaudePlanner against recorded Messages API responses; no network."""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types.beta import BetaMessage
from pydantic import BaseModel

from claudechestra.interfaces import Skill
from claudechestra.models import EventKind, StepPreview, Task, TaskStatus
from claudechestra.modules.loader import LoadReport, ModuleReport
from claudechestra.modules.registry import SkillRegistry
from claudechestra.orchestrator import Orchestrator
from claudechestra.plan_render import render_plan
from claudechestra.planner import ClaudePlanner, PlanningError, make_claude_planner
from claudechestra.planner.claude import LOOKUP_GRACE, MAX_KB_CALLS, AnthropicMessages
from claudechestra.secrets import ANTHROPIC_API_KEY
from tests.fake_module.skills import Echo
from tests.fakes import (
    FETCH_HOSTS,
    BrokenCheckSkill,
    CheckedPathSkill,
    FakeKnowledgeReader,
    FakeMessagesClient,
    FakeModuleSettings,
    FakeNotifier,
    FakeRunner,
    FakeSecretStore,
    FakeTaskStore,
    FetchSkill,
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


# --- read-only KB lookups while planning ---------------------------------------------------------

KB_NOTES = {"notes/shopping.md": "# Shopping\n\n#shopping\n- milk\n"}


def kb_planner(client: FakeMessagesClient, reader: FakeKnowledgeReader) -> ClaudePlanner:
    return ClaudePlanner(client, MODEL, OUTPUT_ROOT, kb=reader)


def tool_results(request: dict[str, Any]) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = request["messages"][-1]["content"]
    return content


def test_kb_tools_offered_only_with_a_reader() -> None:
    plain = FakeMessagesClient(recording("two_steps"))
    planner(plain).plan(task(), SKILLS, RUN_ID)
    with_kb = FakeMessagesClient(recording("two_steps"))
    kb_planner(with_kb, FakeKnowledgeReader()).plan(task(), SKILLS, RUN_ID)

    assert "kb_search" not in [t["name"] for t in plain.requests[0]["tools"]]
    assert [t["name"] for t in with_kb.requests[0]["tools"]] == [
        "audio-tools__wipe_dir",
        "fake__echo",
        "kb_read",
        "kb_search",
    ]
    assert "kb_search" in with_kb.requests[0]["system"]
    assert "kb_search" not in plain.requests[0]["system"]


def test_lookups_are_answered_then_the_plan_is_read() -> None:
    reader = FakeKnowledgeReader(KB_NOTES)
    client = FakeMessagesClient(
        message(text("Looking."), tool_use("kb_search", {"tags": ["shopping"]}, 1)),
        message(tool_use("kb_read", {"path": "notes/shopping.md"}, 2)),
        message(text("Echo the list."), tool_use("fake__echo", {"text": "milk"}, 3)),
    )

    plan = kb_planner(client, reader).plan(task(), SKILLS, RUN_ID)

    assert [s.skill for s in plan.steps] == ["fake.echo"]
    assert plan.summary == "Echo the list."
    assert len(client.requests) == 3
    first, second = tool_results(client.requests[1]), tool_results(client.requests[2])
    assert first[0]["type"] == "tool_result"
    assert first[0]["tool_use_id"] == "toolu_1"
    assert json.loads(first[0]["content"])[0]["path"] == "notes/shopping.md"
    assert second[0]["content"] == KB_NOTES["notes/shopping.md"]
    assert not second[0]["is_error"]
    # The assistant turn is sent back as it came, before the results.
    assistant = client.requests[2]["messages"][-2]
    assert assistant["role"] == "assistant"
    assert [b["type"] for b in assistant["content"]] == ["tool_use"]
    assert len(client.requests[2]["messages"]) == 5
    assert reader.calls == [("search", ("", None, ("shopping",))), ("read", "notes/shopping.md")]


def test_earlier_requests_are_not_changed_by_later_turns() -> None:
    client = FakeMessagesClient(
        message(tool_use("kb_search", {"query": "milk"}, 1)),
        message(text("Done."), tool_use("fake__echo", {"text": "milk"}, 2)),
    )

    kb_planner(client, FakeKnowledgeReader(KB_NOTES)).plan(task(), SKILLS, RUN_ID)

    assert len(client.requests[0]["messages"]) == 1


def test_lookup_error_goes_back_and_planning_continues() -> None:
    client = FakeMessagesClient(
        message(tool_use("kb_read", {"path": "notes/missing.md"}, 1)),
        message(text("No such note."), stop_reason="end_turn"),
    )

    plan = kb_planner(client, FakeKnowledgeReader()).plan(task(), SKILLS, RUN_ID)

    assert plan.steps == []
    [result] = tool_results(client.requests[1])
    assert result["is_error"] is True
    assert "not found" in result["content"]


def test_lookups_mixed_into_the_answer_are_dropped() -> None:
    reader = FakeKnowledgeReader(KB_NOTES)
    client = FakeMessagesClient(
        message(
            text("Echo."),
            tool_use("kb_read", {"path": "notes/shopping.md"}, 1),
            tool_use("fake__echo", {"text": "hi"}, 2),
        )
    )

    plan = kb_planner(client, reader).plan(task(), SKILLS, RUN_ID)

    assert [s.skill for s in plan.steps] == ["fake.echo"]
    assert len(client.requests) == 1
    assert reader.calls == []


def test_lookups_past_the_cap_get_an_error_result() -> None:
    reader = FakeKnowledgeReader(KB_NOTES)
    many = [tool_use("kb_search", {"query": f"q{n}"}, n) for n in range(MAX_KB_CALLS + 1)]
    client = FakeMessagesClient(
        message(*many),
        message(text("Done."), tool_use("fake__echo", {"text": "x"}, 99)),
    )

    plan = kb_planner(client, reader).plan(task(), SKILLS, RUN_ID)

    assert len(plan.steps) == 1
    results = tool_results(client.requests[1])
    assert len(results) == MAX_KB_CALLS + 1
    assert [r["is_error"] for r in results] == [False] * MAX_KB_CALLS + [True]
    assert "lookup limit reached" in results[-1]["content"]
    assert len(reader.calls) == MAX_KB_CALLS


def test_endless_lookups_make_an_invalid_attempt_then_raise() -> None:
    lookup = message(tool_use("kb_search", {"query": "milk"}, 1))
    per_attempt = MAX_KB_CALLS + LOOKUP_GRACE + 1
    client = FakeMessagesClient(*[lookup] * (2 * per_attempt))

    with pytest.raises(PlanningError, match="kept looking up notes"):
        kb_planner(client, FakeKnowledgeReader(KB_NOTES)).plan(task(), SKILLS, RUN_ID)
    assert len(client.requests) == 2 * per_attempt
    retry = client.requests[per_attempt]["messages"]
    assert len(retry) == 1
    assert "kept looking up notes" in retry[0]["content"]


def test_request_log_counts_lookups(caplog: pytest.LogCaptureFixture) -> None:
    client = FakeMessagesClient(
        message(tool_use("kb_search", {"query": "milk"}, 1)),
        message(text("Done."), tool_use("fake__echo", {"text": "milk"}, 2)),
    )

    with caplog.at_level(logging.INFO, logger="claudechestra.planner.claude"):
        kb_planner(client, FakeKnowledgeReader(KB_NOTES)).plan(task(), SKILLS, RUN_ID)

    lines = [r.getMessage() for r in caplog.records if "planner request" in r.getMessage()]
    assert ["kb_calls=0" in lines[0], "kb_calls=1" in lines[1]] == [True, True]


def test_make_claude_planner_passes_the_reader() -> None:
    reader = FakeKnowledgeReader()
    secrets = FakeSecretStore({ANTHROPIC_API_KEY: DUMMY_KEY})

    assert make_claude_planner(secrets, MODEL, OUTPUT_ROOT, kb=reader).kb is reader
    assert make_claude_planner(secrets, MODEL, OUTPUT_ROOT).kb is None


# --- skill checks (task 043) --------------------------------------------------------------------


class OtherChecked(CheckedPathSkill):
    """The same check in another module, whose settings allow a different folder."""

    name = "other.checked"


@pytest.fixture
def bounces(tmp_path: Path) -> Path:
    root = tmp_path / "Bounces"
    root.mkdir()
    (root / "song.wav").write_bytes(b"RIFF")
    return root


def checked_planner(client: FakeMessagesClient, bounces: Path) -> ClaudePlanner:
    registry = SkillRegistry(
        LoadReport(
            modules=(
                ModuleReport(
                    "fake",
                    "0.1.0",
                    "enabled",
                    (),
                    (CheckedPathSkill(), BrokenCheckSkill(), Echo()),
                    FakeModuleSettings(allowed=str(bounces)),
                ),
                ModuleReport(
                    "other",
                    "0.1.0",
                    "enabled",
                    (),
                    (OtherChecked(),),
                    FakeModuleSettings(allowed="/elsewhere"),
                ),
            )
        )
    )
    kb = FakeKnowledgeReader({"fake/profiles/default.md": "x", "fake/profiles/warm.md": "x"})
    return ClaudePlanner(client, MODEL, OUTPUT_ROOT, kb=kb, skills=registry, read_roots=[bounces])


def checked_call(path: Path | str, profile: str = "default", tool: str = "fake__checked") -> Any:
    return message(text("Check it."), tool_use(tool, {"path": str(path), "profile": profile}))


def test_refused_step_is_retried_with_the_check_message(bounces: Path) -> None:
    client = FakeMessagesClient(
        checked_call(bounces / "gone.wav"), checked_call(bounces / "song.wav")
    )

    plan = checked_planner(client, bounces).plan(task(), [CheckedPathSkill()], RUN_ID)

    assert [s.inputs["path"] for s in plan.steps] == [str(bounces / "song.wav")]
    retry = client.requests[1]["messages"][0]["content"]
    assert f"step 1 (fake.checked): {bounces / 'gone.wav'} does not exist" in retry


def test_refused_twice_raises_with_the_skill_message(bounces: Path) -> None:
    bad = checked_call(bounces / "song.wav", profile="cold")
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="no profile 'cold'; profiles: default, warm"):
        checked_planner(client, bounces).plan(task(), [CheckedPathSkill()], RUN_ID)


def test_check_gets_its_own_module_settings(bounces: Path) -> None:
    bad = checked_call(bounces / "song.wav", tool="other__checked")
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="is not under /elsewhere"):
        checked_planner(client, bounces).plan(task(), [OtherChecked()], RUN_ID)


def test_crashing_check_is_reported_not_raised(bounces: Path) -> None:
    bad = message(text("Go."), tool_use("fake__broken_check", {}))
    client = FakeMessagesClient(bad, bad)

    with pytest.raises(PlanningError, match="check failed: RuntimeError: check exploded"):
        checked_planner(client, bounces).plan(task(), [BrokenCheckSkill()], RUN_ID)


def test_refused_step_is_not_previewed(bounces: Path) -> None:
    class Spy(CheckedPathSkill):
        previews = 0

        def preview(self, inputs: BaseModel, output_dir: Path) -> StepPreview:
            Spy.previews += 1
            return super().preview(inputs, output_dir)

    bad = checked_call(bounces / "gone.wav")
    with pytest.raises(PlanningError):
        checked_planner(FakeMessagesClient(bad, bad), bounces).plan(task(), [Spy()], RUN_ID)
    assert Spy.previews == 0


def test_skill_without_check_plans_as_before_with_checks_wired(bounces: Path) -> None:
    client = FakeMessagesClient(message(text("Echo."), tool_use("fake__echo", {"text": "hi"})))

    plan = checked_planner(client, bounces).plan(task(), [Echo()], RUN_ID)

    assert [s.skill for s in plan.steps] == ["fake.echo"]
    assert len(client.requests) == 1


def test_make_claude_planner_passes_skills_and_read_roots(bounces: Path) -> None:
    registry = SkillRegistry(LoadReport(modules=()))
    built = make_claude_planner(
        FakeSecretStore({ANTHROPIC_API_KEY: DUMMY_KEY}),
        MODEL,
        OUTPUT_ROOT,
        skills=registry,
        read_roots=[bounces],
    )
    assert built.skills is registry
    assert built.read_roots == (bounces,)


def test_check_without_a_planner_kb_sees_no_notes(bounces: Path) -> None:
    registry = SkillRegistry(
        LoadReport(
            modules=(
                ModuleReport(
                    "fake",
                    "0.1.0",
                    "enabled",
                    (),
                    (CheckedPathSkill(),),
                    FakeModuleSettings(allowed=str(bounces)),
                ),
            )
        )
    )
    bad = checked_call(bounces / "song.wav")
    no_kb = ClaudePlanner(
        FakeMessagesClient(bad, bad), MODEL, OUTPUT_ROOT, skills=registry, read_roots=[bounces]
    )

    with pytest.raises(PlanningError, match="no profile 'default'; profiles: none"):
        no_kb.plan(task(), [CheckedPathSkill()], RUN_ID)


# --- network hosts (task 044) --------------------------------------------------------------------


def test_steps_carry_their_skills_hosts() -> None:
    registry = SkillRegistry(
        LoadReport(
            modules=(
                ModuleReport(
                    "fake",
                    "0.1.0",
                    "enabled",
                    (),
                    (FetchSkill(), Echo()),
                    FakeModuleSettings(),
                    network={"fake.fetch": FETCH_HOSTS},
                ),
            )
        )
    )
    client = FakeMessagesClient(
        message(
            text("Fetch, then echo."),
            tool_use("fake__fetch", {}, 1),
            tool_use("fake__echo", {"text": "hi"}, 2),
        )
    )
    built = ClaudePlanner(client, MODEL, OUTPUT_ROOT, skills=registry)

    fetch, echo = built.plan(task(), [FetchSkill(), Echo()], RUN_ID).steps

    assert fetch.network == list(FETCH_HOSTS)
    assert echo.network == []


def test_without_a_lookup_steps_have_no_hosts() -> None:
    client = FakeMessagesClient(message(text("Fetch."), tool_use("fake__fetch", {})))

    (step,) = planner(client).plan(task(), [FetchSkill()], RUN_ID).steps

    assert step.network == []
