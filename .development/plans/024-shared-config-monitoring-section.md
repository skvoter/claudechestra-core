# Plan 024 — Allow a `[monitoring]` section in the shared config file

## Summary

`CoreConfig` forbids unknown keys, so a `[monitoring]` table in `~/.config/claudechestra/config.toml` would make `claudechestra run` and `doctor` fail. This task adds `monitoring: dict[str, Any] = {}` to `CoreConfig`, the same as `modules`. Core stores the section but does not validate it; `claudechestra-monitoring` validates it with its own model. Unknown top-level keys stay an error, and the secret-key check still covers the section.

## Steps

1. Tests (below) in `tests/test_config.py`; see the new-section test fail with `extra_forbidden`.
2. Add the field with a short comment.
3. Update `test_minimal_config_loads_with_defaults` (it compares a whole `CoreConfig` and needs `monitoring={}`).
4. `doctor` test, then `make check`.
5. Spec.

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/config.py` | `monitoring: dict[str, Any] = Field(default_factory=dict)`, commented "owned and validated by claudechestra-monitoring" |
| `tests/test_config.py` | new tests; the minimal-config expectation gains `monitoring={}` |
| `tests/test_doctor.py` | one test: a config with `[monitoring]` passes `check_config` |

## Tests first

- `test_monitoring_section_is_kept_unvalidated`: `[monitoring] host = "127.0.0.1"`, `port = 8765`, plus a key core knows nothing about (`refresh_s = 15`) → `config.monitoring == {...}` exactly.
- `test_monitoring_section_secret_keys_are_rejected`: `[monitoring] api_key = "x"` → `ConfigError` naming `monitoring.api_key`.
- `test_monitoring_typo_is_still_an_unknown_key`: `[monitorin]` → `ConfigError` naming it.
- `test_minimal_config_loads_with_defaults`: `monitoring == {}` by default.
- `tests/test_doctor.py::test_config_with_monitoring_section_is_valid`: `write_config` output plus a `[monitoring]` section → `check_config` result OK.

## Spec updates

- `specs/core.md` (Configuration): add "`[monitoring]`: accepted and kept as is for `claudechestra-monitoring`, which validates it; core never reads it."
- Re-read right before editing (021 and 023 also edit `core.md`).

## Risks and [Guess]es

None. The field mirrors `modules`, which already works this way.

## Open questions for the reviewer

None.
