from importlib.metadata import EntryPoint
from pathlib import Path

import pydantic
import pytest

import claudechestra
from claudechestra.config import CoreConfig
from claudechestra.interfaces import ModuleRef
from claudechestra.modules.loader import (
    ENTRY_POINT_GROUP,
    LoadReport,
    ModuleReport,
    RawSettings,
    UnavailableSkill,
    discover,
    load_modules,
    status_of,
)
from claudechestra.modules.registry import SkillRegistry
from tests.fake_module.settings import FakeSettings
from tests.modules.conftest import ModuleFactory, manifest

CORE = "0.1.0.dev0"
FAKE = EntryPoint(name="fake", value="tests.fake_module:module", group=ENTRY_POINT_GROUP)
OPS = EntryPoint(name="ops", value="tests.fake_module_ops:module", group=ENTRY_POINT_GROUP)


def have_all(tool: str) -> str | None:
    return f"/usr/bin/{tool}"


def have_none(tool: str) -> str | None:
    return None


def config(tmp_path: Path, *enabled: str, **modules: dict[str, object]) -> CoreConfig:
    return CoreConfig(vault=tmp_path, enabled_modules=list(enabled), modules=modules)


def load(
    tmp_path: Path,
    *eps: EntryPoint,
    enabled: tuple[str, ...] = ("fake", "mod", "other"),
    core: str = CORE,
    env: dict[str, str] | None = None,
) -> LoadReport:
    return load_modules(list(eps), core, config(tmp_path, *enabled), env=env or {}, which=have_all)


def only(report: LoadReport) -> ModuleReport:
    assert len(report.modules) == 1
    return report.modules[0]


def test_module_ref_is_exported_and_frozen() -> None:
    ref = claudechestra.ModuleRef(package="x")

    assert claudechestra.ModuleRef is ModuleRef
    assert ref.settings_model is None
    with pytest.raises(pydantic.ValidationError):
        ref.package = "y"  # type: ignore[misc]


def test_fake_module_loads_enabled(tmp_path: Path) -> None:
    report = load(tmp_path, FAKE, enabled=("fake",))

    m = only(report)
    assert (m.id, m.version, m.state, m.problems) == ("fake", "0.3.0", "enabled", ())
    assert [s.name for s in m.skills] == ["fake.echo"]
    assert [s.name for s in SkillRegistry(report).enabled_skills()] == ["fake.echo"]
    assert report.problems == ()
    assert m.package == "tests.fake_module"


def test_disabled_module_keeps_package_invalid_has_none(
    tmp_path: Path, make_module: ModuleFactory
) -> None:
    assert only(load(tmp_path, FAKE)).package == "tests.fake_module"
    assert only(load(tmp_path, make_module(skill_name="echo"))).package is None


def test_ops_fake_module_loads_enabled(tmp_path: Path) -> None:
    report = load(tmp_path, OPS, enabled=("ops",))

    m = only(report)
    assert (m.id, m.state, m.problems) == ("ops", "enabled", ())
    assert [(s.name, s.risk) for s in m.skills] == [
        ("ops.say", "read"),
        ("ops.wipe", "destructive"),
        ("ops.wait", "write"),
    ]


def test_settings_merge_and_validate(tmp_path: Path) -> None:
    report = load_modules(
        [FAKE],
        CORE,
        config(tmp_path, "fake", fake={"greeting": "hello"}),
        env={"CLAUDECHESTRA_FAKE_REPEAT": "3"},
        which=have_all,
    )

    assert only(report).settings == FakeSettings(greeting="hello", repeat=3)


def test_settings_without_model_are_raw(tmp_path: Path, make_module: ModuleFactory) -> None:
    report = load(tmp_path, make_module(settings='level = "high"'))

    settings = only(report).settings
    assert isinstance(settings, RawSettings)
    assert settings.model_dump() == {"level": "high"}


def test_invalid_settings_marks_invalid(tmp_path: Path) -> None:
    report = load_modules(
        [FAKE],
        CORE,
        config(tmp_path, "fake", fake={"repeat": "many"}),
        env={},
        which=have_all,
    )

    m = only(report)
    assert m.state == "invalid"
    assert any("settings" in p and "repeat" in p for p in m.problems)


def test_prerelease_core_satisfies_range(tmp_path: Path, make_module: ModuleFactory) -> None:
    module = make_module(core=">=0.1,<0.2")
    assert only(load(tmp_path, module, core="0.1.0.dev0")).state == "enabled"
    assert only(load(tmp_path, module, core="0.1.5")).state == "enabled"


@pytest.mark.parametrize("core", ["0.2.0", "0.2.0.dev0", "0.0.9"])
def test_core_out_of_range_is_invalid(
    tmp_path: Path, make_module: ModuleFactory, core: str
) -> None:
    m = only(load(tmp_path, make_module(core=">=0.1,<0.2"), core=core))

    assert m.state == "invalid"
    assert m.problems == (f"requires core >=0.1,<0.2, running {core}",)
    assert m.skills == ()


def test_entry_point_name_must_match_id(tmp_path: Path, make_module: ModuleFactory) -> None:
    m = only(load(tmp_path, make_module("mod", ep_name="other")))

    assert m.state == "invalid"
    assert "entry point name 'other' does not match module id 'mod'" in m.problems


def test_entry_point_not_module_ref(tmp_path: Path, make_module: ModuleFactory) -> None:
    m = only(load(tmp_path, make_module(init="module = object()\n")))

    assert (m.id, m.state) == ("mod", "invalid")
    assert "is not a claudechestra.ModuleRef" in m.problems[0]


def test_skill_without_prefix_is_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    m = only(load(tmp_path, make_module(skill_name="echo")))

    assert m.state == "invalid"
    assert m.problems == ("skill 'echo': name is 'echo', expected 'mod.echo'",)


def test_skill_risk_mismatch_is_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    m = only(load(tmp_path, make_module(risk="read", skill_risk="write")))

    assert m.state == "invalid"
    assert m.problems == ("skill 'echo': risk is 'write', manifest says 'read'",)


def test_skill_inputs_not_model_is_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    m = only(load(tmp_path, make_module(inputs="dict")))

    assert m.state == "invalid"
    assert m.problems == ("skill 'echo': inputs must be a pydantic BaseModel subclass",)


def test_skill_missing_members_is_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    skills = "class Echo:\n    name = 'mod.echo'\n    risk = 'write'\n"
    m = only(load(tmp_path, make_module(skills=skills)))

    assert m.state == "invalid"
    assert m.problems == (
        "skill 'echo': description must be a string",
        "skill 'echo': inputs must be a pydantic BaseModel subclass",
        "skill 'echo': preview must be callable",
        "skill 'echo': run must be callable",
    )


def test_skill_with_broken_schema_is_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    skills = SKILLS_WITH_BROKEN_SCHEMA
    m = only(load(tmp_path, make_module(skills=skills)))

    assert m.state == "invalid"
    assert m.problems[0].startswith("skill 'echo': input schema: ")


SKILLS_WITH_BROKEN_SCHEMA = """\
from pydantic import BaseModel, ConfigDict


class Opaque:
    pass


class Inputs(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    thing: Opaque


class Echo:
    name = "mod.echo"
    description = "Echo."
    risk = "write"
    inputs = Inputs

    def preview(self, inputs, output_dir): ...

    def run(self, ctx, inputs): ...
"""


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"init": "raise RuntimeError('boom')\n"}, "RuntimeError: boom"),
        ({"skills": "import does_not_exist_anywhere\n"}, "ModuleNotFoundError"),
        ({"skills": None}, "ModuleNotFoundError"),
        ({"write_manifest": False}, "no claudechestra.toml in package"),
        ({"manifest_text": "[module\n"}, "ManifestError: invalid TOML"),
        ({"manifest_text": "[module]\nid = 'mod'\n"}, "ManifestError: invalid manifest"),
    ],
)
def test_broken_module_is_invalid_and_others_still_load(
    tmp_path: Path, make_module: ModuleFactory, kwargs: dict[str, object], expected: str
) -> None:
    broken = make_module(**kwargs)  # type: ignore[arg-type]

    report = load(tmp_path, broken, FAKE)

    bad, good = report.modules
    assert (bad.id, bad.state) == ("mod", "invalid")
    assert expected in bad.problems[0]
    assert good.state == "enabled"
    assert [s.name for s in SkillRegistry(report).enabled_skills()] == ["fake.echo"]


def test_duplicate_module_id_second_invalid(tmp_path: Path, make_module: ModuleFactory) -> None:
    report = load(tmp_path, make_module("mod"), make_module("mod"))

    first, second = report.modules
    assert first.state == "enabled"
    assert second.state == "invalid"
    assert second.problems == ("module id 'mod' already loaded",)


def test_duplicate_after_invalid_first_loads(tmp_path: Path, make_module: ModuleFactory) -> None:
    report = load(tmp_path, make_module("mod", core=">=9"), make_module("mod"))

    assert [m.state for m in report.modules] == ["invalid", "enabled"]


def test_missing_system_tool_disables(tmp_path: Path) -> None:
    report = load_modules([FAKE], CORE, config(tmp_path, "fake"), env={}, which=have_none)

    m = only(report)
    assert m.state == "disabled"
    assert m.problems == ("missing system tool: fake-tool",)
    assert [s.name for s in m.skills] == ["fake.echo"]
    assert SkillRegistry(report).enabled_skills() == []


def test_not_enabled_is_hidden(tmp_path: Path) -> None:
    report = load_modules([FAKE], CORE, config(tmp_path), env={}, which=have_none)

    m = only(report)
    assert m.state == "disabled"
    assert m.problems == ("missing system tool: fake-tool", "not listed in enabled_modules")
    assert SkillRegistry(report).enabled_skills() == []


def test_enabled_but_not_installed_reported(tmp_path: Path) -> None:
    report = load_modules([FAKE], CORE, config(tmp_path, "fake", "ghost"), env={}, which=have_all)

    assert report.problems == ("enabled module 'ghost' is not installed",)


def test_enabled_but_invalid_is_not_reported_missing(
    tmp_path: Path, make_module: ModuleFactory
) -> None:
    report = load(tmp_path, make_module("mod", core=">=9"), enabled=("mod",))

    assert report.problems == ()


def test_manifest_helper_is_valid() -> None:
    assert 'system = ["a"]' in manifest("x", "pkg", system=["a"])


def test_discover_returns_sorted_entry_points() -> None:
    eps = discover()

    assert all(ep.group == ENTRY_POINT_GROUP for ep in eps)
    assert [ep.name for ep in eps] == sorted(ep.name for ep in eps)


# --- per-skill requirements and network (task 044) ----------------------------------------------

DOWNLOAD = """
[[skills]]
name = "download"
entry = "{pkg}.skills:Download"
risk = "read"
requires = ["yt-dlp"]
network = ["youtube.com", "youtu.be"]
"""


def have_all_but_yt_dlp(tool: str) -> str | None:
    return None if tool == "yt-dlp" else f"/usr/bin/{tool}"


def test_missing_skill_tool_leaves_the_module_enabled(
    tmp_path: Path, make_module: ModuleFactory
) -> None:
    ep = make_module("mod", system=["ffmpeg"], extra=DOWNLOAD)

    report = load_modules([ep], CORE, config(tmp_path, "mod"), env={}, which=have_all_but_yt_dlp)

    m = only(report)
    assert (m.state, m.problems) == ("enabled", ())
    assert [s.name for s in m.skills] == ["mod.echo"]
    assert m.unavailable == (UnavailableSkill("mod.download", ("yt-dlp",)),)
    assert m.unavailable[0].reason == "missing system tool yt-dlp"
    assert m.network == {"mod.download": ("youtube.com", "youtu.be")}
    registry = SkillRegistry(report)
    assert [s.name for s in registry.enabled_skills()] == ["mod.echo"]


def test_skill_with_its_tool_is_available_with_hosts(
    tmp_path: Path, make_module: ModuleFactory
) -> None:
    report = load(tmp_path, make_module("mod", extra=DOWNLOAD))

    m = only(report)
    assert [s.name for s in m.skills] == ["mod.echo", "mod.download"]
    assert m.unavailable == ()
    assert SkillRegistry(report).network_for("mod.download") == ("youtube.com", "youtu.be")
    assert SkillRegistry(report).network_for("mod.echo") == ()


def test_missing_module_tool_still_disables(tmp_path: Path, make_module: ModuleFactory) -> None:
    ep = make_module("mod", system=["ffmpeg"], extra=DOWNLOAD)

    m = only(load_modules([ep], CORE, config(tmp_path, "mod"), env={}, which=have_none))

    assert m.state == "disabled"
    assert m.problems == ("missing system tool: ffmpeg",)
    assert m.unavailable == (UnavailableSkill("mod.download", ("yt-dlp",)),)


def test_several_missing_tools_in_the_reason() -> None:
    assert UnavailableSkill("m.x", ("a", "b")).reason == "missing system tools a, b"


def test_status_of_carries_unavailable_skills_and_hosts(
    tmp_path: Path, make_module: ModuleFactory
) -> None:
    ep = make_module("mod", extra=DOWNLOAD)
    m = only(load_modules([ep], CORE, config(tmp_path, "mod"), env={}, which=have_all_but_yt_dlp))

    status = status_of(m)

    assert status.unavailable == {"mod.download": "missing system tool yt-dlp"}
    assert status.network == {"mod.download": ["youtube.com", "youtu.be"]}
    assert (status.id, status.state, status.problems) == ("mod", "enabled", [])
