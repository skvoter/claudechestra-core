# Changelog

## 0.1.0 — 2026-12-08

The first release. Not on PyPI; install from the git tag `v0.1.0`.

### Task loop

- A daemon that polls the vault, plans new task notes and runs approved ones: `new` → `planned` → `approved` → `running` → `done` / `failed`.
- Approval gate: a plan runs only if it is unchanged since approval (plan hash).
- Git sync of the vault: pull with rebase, agent commits limited to the agent's own paths, push.
- Task notes held while they have uncommitted owner edits; finished notes are archived after 7 days untouched.

### Planning and running

- Claude planner: turns a task note into a plan of module skill steps.
- Local runner: runs steps in a separate process with a path jail for inputs and outputs, a run timeout, refusal of destructive steps, and a per-run audit log.
- Knowledge base: a folder of markdown notes under `KB/` that skills can read and write, jailed to that folder.

### Modules

- Module loader from Python entry points, with a `claudechestra.toml` manifest per module: core version range, skills, settings and required system tools.

### Configuration and operations

- `~/.config/claudechestra/config.toml`, per-module settings, environment overrides, and secrets from the macOS Keychain (never in the config file).
- `claudechestra run` (the daemon), with a launchd user agent in `deploy/`.
- `claudechestra doctor`: read-only checks of config, vault, Keychain, tools and modules.

### Monitoring hooks

- `status.json` in the state dir: heartbeat, last poll and sync, pause state, the current run and its step, and module states.
- Daily JSONL event logs (`events/events-YYYY-MM-DD.jsonl`).
- `MarkdownTaskReader`: read-only access to task notes.
- A `[monitoring]` config section that core passes through untouched.
