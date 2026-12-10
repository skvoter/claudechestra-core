# Changelog

## Unreleased

### Running in the background

- `claudechestra service install` installs the launchd agent that runs the daemon at login, replacing the manual `sed`/`launchctl` steps. It runs the installing environment's Python with `--config <absolute path>`, refuses when `doctor` fails (`--force` skips that), and `--print` shows the plist without changing anything. Re-running it is safe and never restarts an unchanged agent. `claudechestra service uninstall` removes it.
- The plist template `deploy/com.claudechestra.core.plist` is gone: the plist is generated in code. An agent installed from the template is replaced by the next `service install`.

## 0.1.2 — 2026-12-09

Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading. Install from the git tag `v0.1.2`.

### Tasks and the inbox

- A plain note with no frontmatter, dropped in `Agent/Inbox/`, becomes a task. The agent adds `status: new` and `created` when it picks the note up.
- Task notes are filed in day folders with sortable names: `Agent/Tasks/2026-12-09/0007-20261209-1210-backup-photos.md` (number, created time, short slug). A small Claude model writes the slug (`namer_model`); the core always cleans it and falls back to the title if the call fails. Archived notes keep their day folder. Notes in the old flat layout still work.

### Planning

- When the model leaves the plan summary empty, the planner fills one in from the steps.
- The planner can search and read the knowledge base (read-only, a few lookups per plan) while planning, so a plan can name the exact note and text it will change.

### Knowledge base

- Tags: a note's tags come from its frontmatter `tags` and inline `#tags`. `search` can filter by tags (a tag also matches nested ones, `project` finds `project/x`), and each result carries its tags.

### Modules

- Built-in `notes` module 0.3.0:
  - `notes.write_note` can add tags to the new note.
  - `notes.find_notes` lists notes by words and tags.
  - `notes.edit_note` edits an existing note in `KB/notes/`: replace text, append, add or remove tags. All edits apply or none do.

### Operations

- More useful logs. Each cycle logs one line with its number and duration. Pulls that brought changes, tasks found, archives and commits are logged as they happen. A step-by-step trace is available with `log_level = "DEBUG"`.
- Stopping is signal-safe. A double SIGTERM (for example `pkill` hitting both `uv run` and the daemon) no longer leaves a "Logging error" traceback, and a stop can no longer hang.

### Upgrading

- Two new optional config keys: `log_level` (default `"INFO"`) and `namer_model` (default `"claude-haiku-5-5"`).
- `claudechestra-monitoring` needs core 0.1.2 to list task notes in day folders.

## 0.1.1 — 2026-12-08

Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading. Install from the git tag `v0.1.1`.

### Modules

- Built-in module `notes`, shipped with the core and opt-in through `enabled_modules`. Its skill `notes.write_note` creates a new markdown note at `KB/notes/<title>.md` and never overwrites an existing one. It lets the whole flow be checked live with the real planner without installing a module.

### Safety

- The command helper also refuses multi-call binaries (`coreutils`, `busybox`, `toybox`), which run any utility named in their arguments, and GNU `grm`, `gmv`, `gdd`.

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
