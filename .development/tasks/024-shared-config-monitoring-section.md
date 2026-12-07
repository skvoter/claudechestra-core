# 024 — Allow a `[monitoring]` section in the shared config file

## Context

`claudechestra-monitoring` takes its settings from the same `~/.config/claudechestra/config.toml`, section `[monitoring]` (`host`, `port`), and also needs core keys from it (`vault`, `state_dir`, `poll_interval_s`, `run_timeout_s`). Spec: `../claudechestra-develop/specs/monitoring.md` (Running).

Today `CoreConfig` has `extra="forbid"` (`config.py`) and spec `core.md` says "Unknown keys are an error". So as soon as the owner adds `[monitoring]` to the file, `claudechestra run` and `doctor` fail with a config error. That has to be fixed in core before monitoring can ship its config.

## Reasoning

Options:
- **Separate config file for monitoring** (`monitoring.toml`): no core change, but two files to keep in sync about `vault`, `state_dir` and the poll interval, which monitoring needs to read anyway. Rejected (duplicated knowledge).
- **Make `CoreConfig` accept any unknown key**: loses typo detection for core keys, which is useful. Rejected.
- **Accept known companion sections, opaque to core**: add `monitoring: dict[str, Any] = {}` to `CoreConfig`, the same as `modules` is today. Core does not validate its contents. The monitoring repo validates its own section with its own model. Unknown top-level keys are still an error. Chosen.

The secret-key check in `load_config` already runs over the whole file, including the new section, so `[monitoring] token = ...` is refused too. Keep that.

## Implementation

### Files

```
src/claudechestra/config.py
tests/test_config.py
```

- `CoreConfig.monitoring: dict[str, Any] = Field(default_factory=dict)` with a short comment: owned and validated by `claudechestra-monitoring`.
- Nothing else in core reads it.

### Tests to write first

- A config with `[monitoring] host = "127.0.0.1"`, `port = 8765` loads, and `config.monitoring == {"host": "127.0.0.1", "port": 8765}`.
- A config with `[monitoring] api_key = "x"` is refused by the secret check.
- An unknown top-level key (`[monitorin]`, a typo) is still an error.
- `doctor` with that config still passes the config check (one test in `tests/test_doctor.py` if the existing fixtures make this a few lines).

## Acceptance criteria

- The shared config file can hold `[monitoring]` without breaking `run` or `doctor`.
- `make check` passes.
- `../claudechestra-develop/specs/core.md` (Configuration) updated in the same PR: lists `[monitoring]` as a section core accepts but does not validate.
- PR into `develop`.

## Out of scope

- The monitoring settings model (monitoring repo, task 001/007 there).

## Open questions

None.
