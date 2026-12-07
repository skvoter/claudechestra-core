# Plan 004 — Config file and Keychain secrets

## Summary

Add a typed, validated `CoreConfig` loaded from `~/.config/claudechestra/config.toml` (`tomllib` + pydantic), a pure `merge_module_settings` for the decided merge order (manifest defaults → `[modules.<id>]` → env), and a `SecretStore` protocol with a `keyring` adapter. Secret-looking keys in the config are rejected with a hint to use the Keychain. Home dir and env are passed in, never read deep inside.

## Steps

1. `uv add keyring`. Check that mypy strict accepts it (keyring ships `py.typed`; if not, add a narrow `[[tool.mypy.overrides]]` for it).
2. **secrets, tests first**: `tests/test_secrets.py` → see `ImportError` → `src/claudechestra/secrets.py`.
3. **config loading, tests first**: `tests/test_config.py` (defaults, `~` expansion, validation errors, secret-key rejection) → see it fail → `src/claudechestra/config.py`.
4. **merge, tests first**: merge-order tests in `tests/test_config.py` → `merge_module_settings`.
5. README: a "Secrets" section with `keyring set claudechestra anthropic_api_key` and `security add-generic-password -s claudechestra -a anthropic_api_key -w`, plus a minimal `config.toml` example.
6. Spec update (see below).
7. `make check` + coverage, small commits (dep / secrets / config / merge / docs+spec / plan), push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/secrets.py`
  - `ANTHROPIC_API_KEY = "anthropic_api_key"`
  - `class SecretStore(Protocol): def get(self, name: str) -> str | None`
  - `class KeyringSecretStore`: `__init__(self, service: str = "claudechestra")`; `get(name)` → `keyring.get_password(service, name)`. This is the only module that imports `keyring`. Keychain mapping: service = `claudechestra`, account = secret name.
  - Note: the module name shadows the stdlib `secrets` only for relative imports. All imports in the package are absolute (`ids.py` does `import secrets` → stdlib), so this is safe. A test asserts `claudechestra.ids.random_suffix()` still works (it already exists in `test_ids.py`).
- `src/claudechestra/config.py`
  - `class ConfigError(Exception)`: message always includes the config file path and, for validation, the dotted field (`config.toml: poll_interval_s: Input should be greater than or equal to 30`).
  - `DEFAULT_PLANNER_MODEL = "claude-opus-5-5"`, the latest Claude model id at implementation time.
  - `default_config_path(home: Path) -> Path` → `home/.config/claudechestra/config.toml`.
  - `class CoreConfig(BaseModel)` with `frozen=True, extra="forbid"`:
    - `vault: Path` (required)
    - `poll_interval_s: int = Field(45, ge=30, le=60)`
    - `state_dir: Path = Path("~/.local/state/claudechestra")` `[Guess]`
    - `output_root: Path = Path("~/AgentOutput")`
    - `allowed_inputs: list[Path] = [~/Music, ~/Movies, ~/Downloads]` `[Guess]` (the vault is always allowed and is added by the path jail in task 009, not stored here)
    - `run_timeout_s: int = Field(1800, gt=0)`
    - `planner_model: str = DEFAULT_PLANNER_MODEL`
    - `enabled_modules: list[str] = []`
    - `modules: dict[str, dict[str, Any]] = {}`
    - `~` expansion: an `after` validator on every path field (`validate_default=True`), which reads `home` from the pydantic validation context (`model_validate(data, context={"home": home})`). Only a leading `~` is expanded, against the injected home. `Path.home()` is never called.
  - `load_config(path: Path, home: Path) -> CoreConfig`: reads the file (a missing file or a TOML syntax error → `ConfigError`), rejects secret-looking keys, then validates (`ValidationError` → `ConfigError` listing each `loc: msg`).
  - `find_secret_keys(data: Mapping[str, Any], prefix="") -> list[str]` (private, `_`): walks nested tables recursively, so `[modules.x]` is included, and returns the dotted keys that look like secrets.
  - `merge_module_settings(defaults: Mapping[str, Any], overrides: Mapping[str, Any], env: Mapping[str, str], module_id: str) -> dict[str, Any]`: pure. Shallow merge `defaults | overrides | env_values`, where `env_values` comes from `CLAUDECHESTRA_<MODULE>_<KEY>` (module id uppercased, `-` → `_`). Env values stay strings, and the module's pydantic settings model coerces them later in the loader (task 013).
- `tests/test_secrets.py`, `tests/test_config.py`, `tests/fakes.py` (`FakeSecretStore`: dict-backed `SecretStore`, reusable by later tasks such as the planner and doctor).

Changed: `pyproject.toml`, `uv.lock` (keyring), `README.md`, `../specs/core.md` (Configuration).

## Tests first

`tests/test_secrets.py`:
- `KeyringSecretStore` against a real in-memory `keyring.backend.KeyringBackend` subclass (`MemoryKeyring`), installed with `keyring.set_keyring` in a fixture that restores the previous backend afterwards. With no mocks, it asserts: a stored `claudechestra/anthropic_api_key` is returned; a missing name gives `None`; a custom `service` only sees its own entries.
- `FakeSecretStore` and `KeyringSecretStore` both type-check as `SecretStore` (a variable annotated with the protocol, so mypy enforces conformance).

`tests/test_config.py` (real TOML files in `tmp_path`, home is `tmp_path / "home"`):
- A minimal config (`vault = "~/Vault"`) loads: `vault == home/"Vault"`, `poll_interval_s == 45`, `state_dir == home/".local/state/claudechestra"`, `output_root == home/"AgentOutput"`, `allowed_inputs == [home/"Music", home/"Movies", home/"Downloads"]`, `run_timeout_s == 1800`, `planner_model == DEFAULT_PLANNER_MODEL`, and `enabled_modules`/`modules` are empty.
- An absolute path is left as is; a full config with `[modules.audio]` round-trips.
- `poll_interval_s = 5` → `ConfigError` whose message contains the file path and `poll_interval_s`. The same holds for `61`.
- An unknown key (`pol_interval = 45`) → `ConfigError` naming `pol_interval`.
- A missing `vault` → `ConfigError` naming `vault`.
- A missing file and invalid TOML → `ConfigError` with the path.
- Secret keys rejected, parametrised: `anthropic_api_key`, `api_key`, `API-KEY`, `apikey`, `github_token`, `[modules.telegram] bot_token`, `password`, `client_secret`. Each → `ConfigError` whose message names the dotted key and mentions the Keychain.
- Not rejected: `[modules.x] max_tokens = 1000` and `tokenizer = "x"`.
- `default_config_path(home)`.

Merge (`merge_module_settings`):
- Defaults alone pass through; config beats defaults; env beats config (`CLAUDECHESTRA_AUDIO_LUFS="-14"` → `"-14"`).
- Other modules' vars are ignored (`CLAUDECHESTRA_VIDEO_LUFS`), as are non-prefixed vars.
- A module id with a dash (`audio-tools` → `CLAUDECHESTRA_AUDIO_TOOLS_<KEY>`).
- An env var for a key that is not in defaults or config is ignored (see `[Guess]`); this also covers the prefix collision `audio` vs `audio_pro`.
- Inputs are not mutated.

## Spec updates

`specs/core.md` → Configuration: list the core keys and defaults, the env-var naming `CLAUDECHESTRA_<MODULE>_<KEY>` (only known keys, values as strings), and "keys that look like secrets are rejected at load time".

## Risks and `[Guess]`es

- `[Guess]` `state_dir = ~/.local/state/claudechestra` (from the task and decisions.md).
- `[Guess]` `allowed_inputs = [~/Music, ~/Movies, ~/Downloads]` (decisions.md #7 is still open).
- `[Guess]` Env var naming is `CLAUDECHESTRA_<MODULE>_<KEY>`, with the module id uppercased and `-` → `_`. **Env vars only override keys already present in defaults or `[modules.<id>]`**. This avoids prefix collisions between module ids (`audio` vs `audio_pro`) and stops typo'd vars from slipping in silently. Values stay strings for the module's model to coerce.
- `[Guess]` The merge is shallow (top-level keys only); nested tables are replaced, not deep-merged.
- `[Guess]` Secret detection splits keys on non-alphanumerics, case-insensitively. A key is rejected if any segment is `token`, `secret` or `password`, if it has adjacent `api`,`key` segments, or if a segment is `apikey`. `secret`/`password` go beyond the task's `*api_key*`/`*token*`. Matching segments instead of a substring is deliberate: it lets a module have `max_tokens` (a plain substring `*token*` would reject it).
- `[Guess]` `planner_model` default `claude-opus-5-5` (latest model id known at implementation time). A cheaper model could be chosen later in config.
- **Deviation from the task**: `load_config(path, home)` takes no `env`. Nothing in core config is overridden by env in this task. Env is only used by `merge_module_settings`, which the module loader calls (task 013). Adding an unused parameter would be a speculative hook. If you want core settings overridable by env too (e.g. `CLAUDECHESTRA_VAULT`), say so and I'll add it.
- Risk: the module name `claudechestra.secrets` shadows the stdlib name. It is harmless with absolute imports, and the task names the file this way.
- Risk: `keyring.set_keyring` is global state. The fixture restores it, and tests don't run in parallel.

## Open questions

1. OK to drop `env` from `load_config` (see the deviation above)?
2. Is the extended secret-key list (`secret`, `password`) and segment matching OK?
3. Planner default: `claude-opus-5-5`, or a cheaper Sonnet/Haiku for planning?
