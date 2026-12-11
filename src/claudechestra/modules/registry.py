"""The skills the planner and runner may use: those of enabled modules only."""

from pydantic import BaseModel

from claudechestra.interfaces import Skill
from claudechestra.modules.loader import LoadReport


class UnknownSkillError(KeyError):
    """No enabled module provides a skill with this name."""


class SkillRegistry:
    def __init__(self, report: LoadReport) -> None:
        self._skills: dict[str, Skill] = {}
        self._settings: dict[str, BaseModel] = {}
        self._network: dict[str, tuple[str, ...]] = {}
        for module in report.modules:
            if module.state != "enabled" or module.settings is None:
                continue
            for skill in module.skills:
                self._skills[skill.name] = skill
                self._settings[skill.name] = module.settings
                self._network[skill.name] = tuple(module.network.get(skill.name, ()))

    def enabled_skills(self) -> list[Skill]:
        """What the planner sees."""
        return list(self._skills.values())

    def get(self, name: str) -> Skill:
        """An enabled skill by full name, e.g. ``audio.master_track``."""
        try:
            return self._skills[name]
        except KeyError:
            raise UnknownSkillError(name) from None

    def settings_for(self, skill_name: str) -> BaseModel:
        """The settings of the module that provides an enabled skill."""
        try:
            return self._settings[skill_name]
        except KeyError:
            raise UnknownSkillError(skill_name) from None

    def network_for(self, skill_name: str) -> tuple[str, ...]:
        """The hosts an enabled skill declares (``()`` for none)."""
        try:
            return self._network[skill_name]
        except KeyError:
            raise UnknownSkillError(skill_name) from None
