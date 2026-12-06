"""Skills as Claude tools: one tool per skill. Pure, no I/O.

Tool names must match ``^[a-zA-Z0-9_-]{1,64}$``, so the dot in ``audio.master_track`` becomes
``__``. The reverse lookup is a dict built here, never a string inverse.
"""

import re
from collections.abc import Sequence

from anthropic.types.beta import BetaToolParam

from claudechestra.interfaces import Skill

_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def tool_name(skill_name: str) -> str:
    """The Claude tool name for a skill name."""
    return skill_name.replace(".", "__")


def build_tools(skills: Sequence[Skill]) -> tuple[list[BetaToolParam], dict[str, Skill]]:
    """Tool definitions sorted by name, and the skill for each tool name.

    Raises ``ValueError`` if a skill name gives an invalid tool name, or two skills give the same.
    """
    by_tool: dict[str, Skill] = {}
    for skill in skills:
        name = tool_name(skill.name)
        if not _TOOL_NAME.match(name):
            raise ValueError(f"skill {skill.name!r} gives an invalid tool name {name!r}")
        if name in by_tool:
            raise ValueError(
                f"skills {by_tool[name].name!r} and {skill.name!r} give the same tool name {name!r}"
            )
        by_tool[name] = skill
    tools: list[BetaToolParam] = [
        {
            "name": name,
            "description": by_tool[name].description,
            "input_schema": by_tool[name].inputs.model_json_schema(),
        }
        for name in sorted(by_tool)
    ]
    return tools, by_tool
