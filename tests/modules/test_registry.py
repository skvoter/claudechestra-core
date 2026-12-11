from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from claudechestra.config import CoreConfig
from claudechestra.modules.loader import ENTRY_POINT_GROUP, load_modules
from claudechestra.modules.registry import SkillRegistry, UnknownSkillError
from tests.fake_module.settings import FakeSettings

FAKE = EntryPoint(name="fake", value="tests.fake_module:module", group=ENTRY_POINT_GROUP)


def registry(tmp_path: Path, *enabled: str) -> SkillRegistry:
    report = load_modules(
        [FAKE],
        "0.1.0",
        CoreConfig(vault=tmp_path, enabled_modules=list(enabled)),
        env={},
        which=lambda tool: tool,
    )
    return SkillRegistry(report)


def test_get_returns_enabled_skill(tmp_path: Path) -> None:
    skill = registry(tmp_path, "fake").get("fake.echo")

    assert skill.name == "fake.echo"
    assert skill.risk == "write"


def test_settings_for_skill(tmp_path: Path) -> None:
    assert registry(tmp_path, "fake").settings_for("fake.echo") == FakeSettings(greeting="hi")


@pytest.mark.parametrize("name", ["fake.nope", "other.echo"])
def test_unknown_skill(tmp_path: Path, name: str) -> None:
    reg = registry(tmp_path, "fake")

    with pytest.raises(UnknownSkillError):
        reg.get(name)
    with pytest.raises(UnknownSkillError):
        reg.settings_for(name)
    with pytest.raises(UnknownSkillError):
        reg.network_for(name)


def test_disabled_module_skill_is_unknown(tmp_path: Path) -> None:
    reg = registry(tmp_path)

    with pytest.raises(UnknownSkillError, match=r"fake\.echo"):
        reg.get("fake.echo")
