# 004 — Config file and Keychain secrets

## Context

Phase 1. Almost every component needs settings: vault path, poll interval, enabled modules, allowed folders, Claude model, state dir, per-module overrides. Secrets (Anthropic key) come from the macOS Keychain. See `../specs/core.md` (Configuration), `../specs/safety.md` (Secrets), `../specs/monitoring.md` (`state_dir`).

Doing this early lets later tasks take a typed settings object instead of inventing their own.

## Reasoning

- One `pydantic` model for `~/.config/claudechestra/config.toml`, parsed with `tomllib`, so every setting has one source and a default.
- Module settings merge order is decided: manifest defaults → `[modules.<id>]` → env vars. Implement it as a pure function the loader calls.
- Secrets go through `keyring`, behind a tiny `SecretStore` protocol so tests use an in-memory fake (the Keychain is a true boundary).

## Implementation

### Files

```
src/claudechestra/config.py
src/claudechestra/secrets.py
tests/test_config.py
tests/test_secrets.py
```

Add `keyring` as a dependency.

### `config.py`

- `CoreConfig`:
  - `vault: Path` (required)
  - `poll_interval_s: int = 45` (30-60)
  - `state_dir: Path = ~/.local/state/claudechestra` [Guess]
  - `output_root: Path = ~/AgentOutput`
  - `allowed_inputs: list[Path] = [~/Music, ~/Movies, ~/Downloads]` (the vault is always allowed; [Open] exact list)
  - `run_timeout_s: int = 1800`
  - `planner_model: str` (default to the latest Claude model id at implementation time; check with the `claude-api` skill)
  - `enabled_modules: list[str] = []`
  - `modules: dict[str, dict[str, Any]] = {}`
- `load_config(path: Path, env: Mapping[str, str]) -> CoreConfig`: expands `~`, validates, raises `ConfigError` with the file path and field on failure.
- `merge_module_settings(defaults, overrides, env, module_id) -> dict`: env vars named `CLAUDECHESTRA_<MODULE>_<KEY>` (uppercase) [Guess].
- Pass `env` and the home dir in; don't read `os.environ` or `Path.home()` deep inside.

### `secrets.py`

- `SecretStore` protocol: `get(name) -> str | None`.
- `KeyringSecretStore(service="claudechestra")` adapter. The only module that imports `keyring`.
- `ANTHROPIC_API_KEY = "anthropic_api_key"` constant (one source for secret names).

### Tests to write first

- Minimal config (only `vault`) loads with defaults; `~` expands against an injected home.
- Invalid values (`poll_interval_s = 5`, unknown key) fail with readable errors.
- Merge order: env beats config beats defaults; other modules' env vars are ignored.
- `KeyringSecretStore` gets a real test with a keyring test backend (e.g. an in-memory `keyring.backend.KeyringBackend` subclass set via `keyring.set_keyring`), with no mocks.

## Acceptance criteria

- Typed config with defaults matching the specs; merge function; secret store adapter plus fake.
- No secrets accepted in `config.toml`: a key named like `*api_key*` or `*token*` is rejected with a hint to use the Keychain.
- `make check` passes; PR into `develop`.

## Out of scope

- A CLI command to set secrets (document `security add-generic-password` / `keyring set` in the README for now). `doctor` (task 016).

## Open questions

- Exact allowed folders (decisions.md #7). Ship the spec defaults as `[Guess]`.
