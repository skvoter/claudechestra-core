"""Core settings from `~/.config/claudechestra/config.toml`, and module settings merge."""

import re
import tomllib
from collections.abc import Mapping
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator

DEFAULT_PLANNER_MODEL = "claude-opus-5-5"
DEFAULT_NAMER_MODEL = "claude-haiku-5-5"  # [Guess] small and cheap: one short call per new task
ENV_PREFIX = "CLAUDECHESTRA"


class ConfigError(Exception):
    """The config file is missing, unreadable or invalid."""


def default_config_path(home: Path) -> Path:
    return home / ".config/claudechestra/config.toml"


def _expand_home(path: Path, home: Path | None) -> Path:
    if home is None or not path.parts or path.parts[0] != "~":
        return path
    return home.joinpath(*path.parts[1:])


class CoreConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", validate_default=True)

    vault: Path
    poll_interval_s: int = Field(default=45, ge=30, le=60)
    state_dir: Path = Path("~/.local/state/claudechestra")  # [Guess]
    output_root: Path = Path("~/AgentOutput")
    allowed_inputs: list[Path] = Field(  # [Guess] exact list open (decisions.md #7)
        default_factory=lambda: [Path("~/Music"), Path("~/Movies"), Path("~/Downloads")]
    )
    run_timeout_s: int = Field(default=1800, gt=0)
    planner_model: str = DEFAULT_PLANNER_MODEL
    namer_model: str = DEFAULT_NAMER_MODEL
    """Model that suggests the slug of a new task note's file name."""
    log_level: Literal["DEBUG", "INFO", "WARNING"] = "INFO"
    """Level of the daemon log; ``DEBUG`` traces every step of each cycle."""
    enabled_modules: list[str] = Field(default_factory=list)
    modules: dict[str, dict[str, Any]] = Field(default_factory=dict)
    monitoring: dict[str, Any] = Field(default_factory=dict)
    """``[monitoring]``: owned and validated by claudechestra-monitoring; core never reads it."""

    @field_validator("vault", "state_dir", "output_root", mode="after")
    @classmethod
    def _expand_path(cls, value: Path, info: ValidationInfo) -> Path:
        return _expand_home(value, _home(info))

    @field_validator("allowed_inputs", mode="after")
    @classmethod
    def _expand_paths(cls, value: list[Path], info: ValidationInfo) -> list[Path]:
        home = _home(info)
        return [_expand_home(p, home) for p in value]


def _home(info: ValidationInfo) -> Path | None:
    context = info.context
    if isinstance(context, Mapping):
        home = context.get("home")
        if isinstance(home, Path):
            return home
    return None


def _looks_like_secret(key: str) -> bool:
    parts = [p for p in re.split(r"[^a-z0-9]+", key.lower()) if p]
    if any(p in {"token", "secret", "password", "apikey"} for p in parts):
        return True
    return any(a == "api" and b == "key" for a, b in pairwise(parts))


def _find_secret_keys(data: Mapping[str, Any], prefix: str = "") -> list[str]:
    found: list[str] = []
    for key, value in data.items():
        dotted = f"{prefix}{key}"
        if _looks_like_secret(key):
            found.append(dotted)
        if isinstance(value, Mapping):
            found.extend(_find_secret_keys(value, f"{dotted}."))
    return found


def load_config(path: Path, home: Path) -> CoreConfig:
    """Read and validate the config file; `~` expands against `home`."""
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except OSError as e:
        raise ConfigError(f"{path}: cannot read config: {e.strerror or e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: invalid TOML: {e}") from e

    secret_keys = _find_secret_keys(data)
    if secret_keys:
        raise ConfigError(
            f"{path}: secrets are not allowed in the config ({', '.join(secret_keys)}); "
            "store them in the macOS Keychain instead (see README, Secrets)"
        )

    try:
        return CoreConfig.model_validate(data, context={"home": home})
    except ValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise ConfigError(f"{path}: {problems}") from e


def merge_module_settings(
    defaults: Mapping[str, Any],
    overrides: Mapping[str, Any],
    env: Mapping[str, str],
    module_id: str,
) -> dict[str, Any]:
    """Manifest defaults, then `[modules.<id>]`, then `CLAUDECHESTRA_<MODULE>_<KEY>` env vars.

    Env vars only override keys already known from defaults or config; their values stay
    strings for the module's settings model to coerce. The merge is shallow.
    """
    merged = {**defaults, **overrides}
    prefix = f"{ENV_PREFIX}_{module_id.upper().replace('-', '_')}_"
    for name, value in env.items():
        if name.startswith(prefix):
            key = name.removeprefix(prefix).lower()
            if key in merged:
                merged[key] = value
    return merged
