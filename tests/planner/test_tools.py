"""Skill <-> Claude tool mapping."""

import pytest

from claudechestra.planner.tools import build_tools, tool_name
from tests.fake_module.skills import Echo
from tests.planner.skills import Named, Wipe, WipeInputs


@pytest.mark.parametrize(
    ("skill", "tool"),
    [
        ("audio.master_track", "audio__master_track"),
        ("video-tools.cut", "video-tools__cut"),
        ("mod2.step_3", "mod2__step_3"),
        ("fake.echo", "fake__echo"),
    ],
)
def test_tool_name_replaces_dots(skill: str, tool: str) -> None:
    assert tool_name(skill) == tool


@pytest.mark.parametrize(
    "name", ["audio.master_track", "video-tools.cut", "mod2.step_3", "a.b.c", "x_y-z.Q9"]
)
def test_lookup_round_trips(name: str) -> None:
    _, by_tool = build_tools([Named(name)])
    assert by_tool[tool_name(name)].name == name


@pytest.mark.parametrize("name", ["audio.has space", "a." + "x" * 70, "", "audio.ü"])
def test_invalid_tool_name_is_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="tool name"):
        build_tools([Named(name)])


def test_colliding_tool_names_are_rejected() -> None:
    with pytest.raises(ValueError, match="same tool name"):
        build_tools([Named("a.b__c"), Named("a__b.c")])


def test_tool_definition_uses_description_and_schema_sorted_by_name() -> None:
    tools, _ = build_tools([Wipe(), Echo()])
    assert [t["name"] for t in tools] == ["audio-tools__wipe_dir", "fake__echo"]
    wipe = tools[0]
    assert wipe["description"] == Wipe.description
    assert wipe["input_schema"] == WipeInputs.model_json_schema()
