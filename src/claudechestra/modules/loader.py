"""Discover installed modules, validate them and report their state.

``discover`` is the only part that looks at the installed environment; ``load_modules``
works on any list of entry points, so tests can point it at packages on ``sys.path``.
A module that fails validation is reported ``invalid`` and skipped; one whose system
requirements are missing, or that is not enabled in the config, is ``disabled``. A skill whose
own ``requires`` are missing is *unavailable*: left out of the module's skills, the module
itself unaffected.
Nothing a module does at load time raises out of ``load_modules``.
"""

import importlib
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from importlib.metadata import EntryPoint, entry_points
from typing import Literal, cast

from packaging.specifiers import SpecifierSet
from packaging.version import Version
from pydantic import BaseModel, ConfigDict, ValidationError

from claudechestra.config import CoreConfig, merge_module_settings
from claudechestra.interfaces import ModuleRef, Skill
from claudechestra.models import ModuleStatus
from claudechestra.modules.manifest import Manifest, SkillEntry, parse_manifest

ENTRY_POINT_GROUP = "claudechestra.modules"
MANIFEST_FILE = "claudechestra.toml"

ModuleState = Literal["enabled", "disabled", "invalid"]
Which = Callable[[str], str | None]


class RawSettings(BaseModel):
    """Settings of a module that declares no settings model: the merged dict as is."""

    model_config = ConfigDict(frozen=True, extra="allow")


@dataclass(frozen=True)
class UnavailableSkill:
    """A skill left out because system tools it alone requires are missing."""

    name: str
    missing: tuple[str, ...]

    @property
    def reason(self) -> str:
        plural = "s" if len(self.missing) > 1 else ""
        return f"missing system tool{plural} {', '.join(self.missing)}"


@dataclass(frozen=True)
class ModuleReport:
    """One module's load outcome; feeds ``doctor``, ``module list`` and ``status.json``."""

    id: str
    version: str | None
    state: ModuleState
    problems: tuple[str, ...] = ()
    skills: tuple[Skill, ...] = ()
    """Validated skills; empty when ``invalid``."""
    settings: BaseModel | None = None
    """Validated settings; ``None`` when ``invalid``."""
    package: str | None = None
    """The module's package (``ModuleRef.package``, holds ``kb_seed/``); ``None`` if invalid."""
    unavailable: tuple[UnavailableSkill, ...] = ()
    """Valid skills left out of ``skills`` for a missing tool of their own."""
    network: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    """Full skill name -> declared hosts, for every skill that declares any."""


def status_of(report: ModuleReport) -> ModuleStatus:
    """A module's load outcome as ``status.json`` and ``module list --json`` show it."""
    return ModuleStatus(
        id=report.id,
        version=report.version,
        state=report.state,
        problems=list(report.problems),
        unavailable={u.name: u.reason for u in report.unavailable},
        network={name: list(hosts) for name, hosts in report.network.items()},
    )


@dataclass(frozen=True)
class LoadReport:
    modules: tuple[ModuleReport, ...]
    problems: tuple[str, ...] = ()
    """Problems not tied to an installed module, e.g. an enabled module that is missing."""


def discover() -> list[EntryPoint]:
    """Installed modules' entry points, sorted by name."""
    return sorted(entry_points(group=ENTRY_POINT_GROUP), key=lambda ep: ep.name)


def load_modules(
    entry_points: Sequence[EntryPoint],
    core_version: str,
    config: CoreConfig,
    *,
    env: Mapping[str, str],
    which: Which = shutil.which,
) -> LoadReport:
    """Load every entry point; never raises because of a broken module."""
    reports: list[ModuleReport] = []
    loaded: set[str] = set()
    for ep in entry_points:
        try:
            report = _load_one(ep, core_version, config, env, which, loaded)
        except Exception as e:
            report = _invalid(ep.name, None, f"{type(e).__name__}: {e}")
        if report.state != "invalid":
            loaded.add(report.id)
        reports.append(report)
    installed = {r.id for r in reports}
    problems = tuple(
        f"enabled module {m!r} is not installed"
        for m in config.enabled_modules
        if m not in installed
    )
    return LoadReport(tuple(reports), problems)


def _invalid(module_id: str, version: str | None, *problems: str) -> ModuleReport:
    return ModuleReport(module_id, version, "invalid", problems)


def _load_one(
    ep: EntryPoint,
    core_version: str,
    config: CoreConfig,
    env: Mapping[str, str],
    which: Which,
    loaded: set[str],
) -> ModuleReport:
    ref = ep.load()
    if not isinstance(ref, ModuleRef):
        return _invalid(ep.name, None, f"entry point {ep.value!r} is not a claudechestra.ModuleRef")
    manifest_file = resources.files(ref.package) / MANIFEST_FILE
    if not manifest_file.is_file():
        return _invalid(ep.name, None, f"no {MANIFEST_FILE} in package {ref.package!r}")
    manifest = parse_manifest(manifest_file.read_text(encoding="utf-8"))
    info = manifest.module

    problems = _identity_problems(ep.name, manifest, core_version, loaded)
    if problems:
        return _invalid(info.id, info.version, *problems)

    skills: list[Skill] = []
    unavailable: list[UnavailableSkill] = []
    network: dict[str, tuple[str, ...]] = {}
    for entry in manifest.skills:
        skill = _import_skill(entry.entry)
        skill_problems = _skill_problems(skill, info.id, entry)
        problems.extend(skill_problems)
        if skill_problems:
            continue
        name = f"{info.id}.{entry.name}"
        if entry.network:
            network[name] = tuple(entry.network)
        if missing := tuple(t for t in entry.requires if which(t) is None):
            unavailable.append(UnavailableSkill(name, missing))
        else:
            skills.append(cast(Skill, skill))

    merged = merge_module_settings(manifest.settings, config.modules.get(info.id, {}), env, info.id)
    try:
        settings = (ref.settings_model or RawSettings).model_validate(merged)
    except ValidationError as e:
        problems.extend(
            f"settings: {'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        )
    if problems:
        return _invalid(info.id, info.version, *problems)

    reasons = [
        f"missing system tool: {t}" for t in manifest.requirements.system if which(t) is None
    ]
    if info.id not in config.enabled_modules:
        reasons.append("not listed in enabled_modules")
    state: ModuleState = "disabled" if reasons else "enabled"
    return ModuleReport(
        info.id,
        info.version,
        state,
        tuple(reasons),
        tuple(skills),
        settings,
        ref.package,
        tuple(unavailable),
        network,
    )


def _identity_problems(
    ep_name: str, manifest: Manifest, core_version: str, loaded: set[str]
) -> list[str]:
    info = manifest.module
    problems: list[str] = []
    if ep_name != info.id:
        problems.append(f"entry point name {ep_name!r} does not match module id {info.id!r}")
    if info.id in loaded:
        problems.append(f"module id {info.id!r} already loaded")
    # A core pre-release counts as its release: 0.1.0.dev0 satisfies >=0.1,<0.2.
    if not SpecifierSet(info.core).contains(Version(core_version).base_version):
        problems.append(f"requires core {info.core}, running {core_version}")
    return problems


def _import_skill(entry: str) -> object:
    module_path, attr = entry.split(":")
    obj: object = getattr(importlib.import_module(module_path), attr)
    return obj() if isinstance(obj, type) else obj


def _skill_problems(skill: object, module_id: str, entry: SkillEntry) -> list[str]:
    label = f"skill {entry.name!r}"
    expected = f"{module_id}.{entry.name}"
    problems: list[str] = []
    name = getattr(skill, "name", None)
    if name != expected:
        problems.append(f"{label}: name is {name!r}, expected {expected!r}")
    if not isinstance(getattr(skill, "description", None), str):
        problems.append(f"{label}: description must be a string")
    risk = getattr(skill, "risk", None)
    if risk != entry.risk:
        problems.append(f"{label}: risk is {risk!r}, manifest says {entry.risk!r}")
    inputs = getattr(skill, "inputs", None)
    if not (isinstance(inputs, type) and issubclass(inputs, BaseModel)):
        problems.append(f"{label}: inputs must be a pydantic BaseModel subclass")
    else:
        try:
            inputs.model_json_schema()
        except Exception as e:
            problems.append(f"{label}: input schema: {e}")
    problems.extend(
        f"{label}: {method} must be callable"
        for method in ("preview", "run")
        if not callable(getattr(skill, method, None))
    )
    return problems
