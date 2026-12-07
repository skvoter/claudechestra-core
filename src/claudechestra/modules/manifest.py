"""The module manifest (``claudechestra.toml``): typed model and a pure parser.

Finding the file, importing entry points and checking the core version range
are the loader's job; this module only turns text into a validated ``Manifest``.
"""

import tomllib
from collections import Counter
from typing import Annotated, Any, Self

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

from claudechestra.models import Risk

IDENTIFIER = r"^[a-z][a-z0-9_]*$"
"""Module ids and skill names; the loader joins them as ``<id>.<name>``."""

ENTRY = r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$"
"""An importable ``module.path:Attribute`` reference."""

Identifier = Annotated[str, Field(pattern=IDENTIFIER)]
Entry = Annotated[str, Field(pattern=ENTRY)]


class ManifestError(ValueError):
    """A manifest is not valid TOML or breaks the schema; the message lists every problem."""


def _check_version(value: str) -> str:
    try:
        Version(value)
    except InvalidVersion as e:
        raise ValueError(f"invalid version {value!r}") from e
    return value


def _check_specifier(value: str) -> str:
    try:
        SpecifierSet(value)
    except InvalidSpecifier as e:
        raise ValueError(f"invalid version specifier {value!r}") from e
    return value


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModuleInfo(_Model):
    """The ``[module]`` table: identity and compatible core versions."""

    id: Identifier
    name: str
    version: Annotated[str, AfterValidator(_check_version)]
    core: Annotated[str, AfterValidator(_check_specifier)]
    """Compatible core versions, e.g. ``>=0.1,<0.2``; checked against the core by the loader."""
    description: str


class Requirements(_Model):
    """The ``[requirements]`` table: system tools checked by ``claudechestra doctor``."""

    system: list[str] = []


class SkillEntry(_Model):
    """One ``[[skills]]`` entry; ``name`` has no module prefix (the loader adds ``<id>.``)."""

    name: Identifier
    entry: Entry
    risk: Risk


class Provides(_Model):
    """The ``[provides]`` table: core interfaces this module implements."""

    notifier: Entry | None = None
    task_store: Entry | None = None
    knowledge_base: Entry | None = None

    def is_empty(self) -> bool:
        return self.notifier is None and self.task_store is None and self.knowledge_base is None


class Manifest(_Model):
    """A whole ``claudechestra.toml``."""

    module: ModuleInfo
    requirements: Requirements = Requirements()
    settings: dict[str, Any] = {}
    """Raw defaults; typed by the module's own settings model at load time."""
    skills: list[SkillEntry] = []
    provides: Provides | None = None

    @model_validator(mode="after")
    def _check_contents(self) -> Self:
        duplicates = sorted(n for n, c in Counter(s.name for s in self.skills).items() if c > 1)
        if duplicates:
            raise ValueError(f"duplicate skill names: {', '.join(duplicates)}")
        if not self.skills and (self.provides is None or self.provides.is_empty()):
            raise ValueError("declare at least one of [[skills]] or [provides]")
        return self


def parse_manifest(text: str) -> Manifest:
    """Parse and validate manifest text; raise one ``ManifestError`` listing every problem."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ManifestError(f"invalid TOML: {e}") from e
    try:
        return Manifest.model_validate(data)
    except ValidationError as e:
        lines = [
            f"{'.'.join(str(part) for part in err['loc']) or '<manifest>'}: {err['msg']}"
            for err in e.errors()
        ]
        raise ManifestError("invalid manifest:\n" + "\n".join(lines)) from e
