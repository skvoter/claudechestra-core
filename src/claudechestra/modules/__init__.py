"""Module support: manifest schema, loader and skill registry."""

from claudechestra.modules.loader import (
    LoadReport,
    ModuleReport,
    ModuleState,
    RawSettings,
    discover,
    load_modules,
)
from claudechestra.modules.manifest import Manifest, ManifestError, parse_manifest
from claudechestra.modules.registry import SkillRegistry, UnknownSkillError

__all__ = [
    "LoadReport",
    "Manifest",
    "ManifestError",
    "ModuleReport",
    "ModuleState",
    "RawSettings",
    "SkillRegistry",
    "UnknownSkillError",
    "discover",
    "load_modules",
    "parse_manifest",
]
