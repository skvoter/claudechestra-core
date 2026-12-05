# 016 — `claudechestra doctor`

## Context

Phase 1 CLI command (`../specs/core.md` CLI): checks system requirements of all modules, config, Keychain secrets and the vault clone. Users run it after install and when something fails (`Troubleshooting` docs). Depends on 004 (config, secrets), 013 (load report), 006 (git).

## Reasoning

- Each check is a small function returning `CheckResult(name, ok, detail, hint)`; the command just runs them and prints a table. Checks take their dependencies as arguments, so tests use fakes and `tmp_path` repos.

## Implementation

### Files

```
src/claudechestra/doctor.py
src/claudechestra/cli.py               # add `doctor`
tests/test_doctor.py
```

### Checks

1. Config file exists and validates (path shown; errors from `ConfigError`).
2. Anthropic API key present in the Keychain (never print the value).
3. Vault: path exists, is a git repo, has a remote, has `Agent/Inbox`, `Agent/Tasks`, `Agent/Logs`; no rebase in progress; `Agent/STOP.md` present → warning, not failure.
4. Allowed input folders and output root exist (warning if missing).
5. Modules: from `LoadReport`, each module's state and problems (missing `ffmpeg`, bad core range).
6. `git` on PATH.

Output: one line per check with ✓ / ! / ✗, plus hints. Exit code 0 if no ✗, 1 otherwise. `--json` flag for scripts [Guess].

### Tests to write first

- Healthy setup (tmp vault repo, fake secret store with key, fake module) → all ✓, exit 0.
- Missing key → ✗ with a hint naming the Keychain command; value never printed.
- Module missing a system tool → reported as disabled with the tool name.
- `STOP.md` → warning, exit 0.
- CLI test via `typer.testing.CliRunner` with the dependencies injected (composition function takes overrides).

## Acceptance criteria

- `make check` passes; PR into `develop`. README documents `doctor`.

## Out of scope

- Fixing problems automatically. Creating the vault layout (could be a later `claudechestra init`).
