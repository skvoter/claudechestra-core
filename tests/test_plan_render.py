import re

import pytest

from claudechestra.models import Plan, Step
from claudechestra.plan_render import (
    extract_plan_block,
    normalise,
    parse_plan_block,
    plan_sha,
    render_plan,
)
from claudechestra.vault.note import PLAN_END, PLAN_START, replace_section

RUN_ID = "20261205-2110-a3f9"
NOTE = "---\nstatus: new\ncreated: 2026-12-05T21:10\n---\n# Master\n\nDo it.\n"


def make_plan(**overrides: object) -> Plan:
    step = Step(
        skill="audio.master_track",
        inputs={"source": "~/Music/beat_042.wav", "lufs": -14},
        outputs=[f"~/AgentOutput/{RUN_ID}/beat_042.wav"],
        commands=["ffmpeg -i beat_042.wav -af loudnorm out.wav"],
        risk="write",
    )
    fields: dict[str, object] = {"steps": [step], "summary": "Master the track.", "run_id": RUN_ID}
    fields.update(overrides)
    return Plan.model_validate(fields)


def test_render_lists_summary_and_each_step_field_inside_markers() -> None:
    text = render_plan(make_plan())
    assert text.startswith(PLAN_START)
    assert text.rstrip().endswith(PLAN_END)
    for part in (
        "Master the track.",
        "audio.master_track",
        "~/Music/beat_042.wav",
        "-14",
        f"~/AgentOutput/{RUN_ID}/beat_042.wav",
        "ffmpeg -i beat_042.wav -af loudnorm out.wav",
        "write",
    ):
        assert part in text


def test_render_is_deterministic_and_round_trips() -> None:
    plan = make_plan()
    assert render_plan(plan) == render_plan(make_plan())
    block = extract_plan_block(render_plan(plan))
    assert block is not None
    assert parse_plan_block(block) == plan


def test_zero_step_plan_says_nothing_will_run() -> None:
    plan = make_plan(steps=[], summary="No skill fits this request.")
    text = render_plan(plan)
    assert "nothing will run" in text.lower()
    block = extract_plan_block(text)
    assert block is not None
    assert parse_plan_block(block) == plan


def test_empty_summary_rendering_and_hash_are_stable() -> None:
    # Plans written by core 0.1.1 can have an empty summary. Their hash must not change, or an
    # upgrade would turn approving them into a plan_hash_mismatch.
    step = Step(
        skill="notes.write_note",
        inputs={"title": "Live check", "body": "Hi"},
        outputs=["KB/notes/Live check.md"],
        commands=[],
        risk="write",
    )
    rendered = render_plan(Plan(steps=[step], summary="", run_id="20261208-0231-32ce"))

    assert rendered.splitlines()[1] == "**Summary:** "
    assert plan_sha(rendered) == "f6138db004227b4b"


def test_sha_is_16_lowercase_hex() -> None:
    assert re.fullmatch(r"[0-9a-f]{16}", plan_sha(render_plan(make_plan())))


def test_sha_ignores_phone_editor_whitespace() -> None:
    text = render_plan(make_plan())
    phone = "\r\n\r\n" + "\r\n".join(line + "  \t" for line in text.split("\n")) + "\r\n\r\n"
    assert plan_sha(phone) == plan_sha(text)
    assert normalise(phone) == normalise(text)


@pytest.mark.parametrize(
    "edit",
    [
        ("ffmpeg -i", "rm -rf ~ ; ffmpeg -i"),
        ("~/Music/beat_042.wav", "~/Music/other.wav"),
        ("write", "destructive"),
    ],
)
def test_sha_changes_when_content_changes(edit: tuple[str, str]) -> None:
    text = render_plan(make_plan())
    old, new = edit
    assert old in text
    assert plan_sha(text.replace(old, new, 1)) != plan_sha(text)


def test_hostile_planner_text_cannot_break_the_note() -> None:
    plan = make_plan(
        summary="ok\n## Result\n# Title\n<!-- plan:end -->\n-->",
        steps=[
            Step(
                skill="x.y",
                inputs={"a": "--> <!-- plan:start -->", "b": "`tick` ```"},
                outputs=["a`b"],
                commands=["echo ```\n## Result", "echo <!-- hi -->"],
                risk="read",
            )
        ],
    )
    text = render_plan(plan)
    # exactly one marker pair
    assert text.count(PLAN_START) == 1
    assert text.count(PLAN_END) == 1
    # no level 1/2 headings: the note editor accepts the block
    note = replace_section(NOTE, "Plan", text)
    block = extract_plan_block(note)
    assert block is not None
    assert parse_plan_block(block) == plan


def test_extract_none_one_or_two_blocks() -> None:
    text = render_plan(make_plan())
    assert extract_plan_block(None) is None
    assert extract_plan_block("feedback only\n") is None
    assert extract_plan_block("feedback\n" + text + "\nmore") == text.strip()
    assert extract_plan_block(text + "\n" + text) is None
    assert extract_plan_block(PLAN_START + "\nno end\n") is None


def test_parse_rejects_missing_or_invalid_data() -> None:
    assert parse_plan_block(f"{PLAN_START}\nhello\n{PLAN_END}") is None
    assert parse_plan_block(f"{PLAN_START}\n<!-- plan:data {{nope -->\n{PLAN_END}") is None
    assert parse_plan_block(f'{PLAN_START}\n<!-- plan:data {{"steps": 1}} -->\n{PLAN_END}') is None


def test_extract_rejects_end_marker_before_start() -> None:
    assert extract_plan_block(f"{PLAN_END}\n{PLAN_START}") is None


def test_step_without_inputs_outputs_or_commands_says_none() -> None:
    step = Step(skill="kb.lookup", inputs={}, outputs=[], commands=[], risk="read")
    text = render_plan(make_plan(steps=[step]))
    assert "**Inputs:** none" in text
    assert "**Outputs:** none" in text
    assert "**Commands:** none" in text


# --- network hosts (task 044) --------------------------------------------------------------------


def network_plan(*hosts: str) -> Plan:
    plan = make_plan()
    return plan.model_copy(
        update={"steps": [plan.steps[0].model_copy(update={"network": list(hosts)})]}
    )


def test_network_line_after_risk_only_when_hosts_are_declared() -> None:
    with_hosts = render_plan(network_plan("youtube.com", "youtu.be"))
    assert "- **Risk:** write\n- **Network:** youtube.com, youtu.be\n" in with_hosts
    assert "Network" not in render_plan(make_plan()).replace('"network"', "")


def test_a_plan_without_hosts_renders_as_before_044() -> None:
    """Plans written before 044 must keep their hash: no Network line, no ``network`` key."""
    old_data = (
        '{"steps":[{"skill":"audio.master_track","inputs":{"source":"~/Music/beat_042.wav",'
        '"lufs":-14},"outputs":["~/AgentOutput/20261205-2110-a3f9/beat_042.wav"],'
        '"commands":["ffmpeg -i beat_042.wav -af loudnorm out.wav"],"risk":"write"}],'
        '"summary":"Master the track.","run_id":"20261205-2110-a3f9"}'
    )
    rendered = render_plan(make_plan())
    assert f"<!-- plan:data {old_data} -->" in rendered
    assert parse_plan_block(rendered) == make_plan()


def test_hosts_change_the_hash_and_round_trip() -> None:
    one = render_plan(network_plan("youtube.com"))
    two = render_plan(network_plan("youtube.com", "youtu.be"))
    assert plan_sha(one) != plan_sha(two) != plan_sha(render_plan(make_plan()))
    assert parse_plan_block(two) == network_plan("youtube.com", "youtu.be")
