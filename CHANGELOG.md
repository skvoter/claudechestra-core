# Changelog

## 0.1.4 — 2026-12-11

Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading. Install from the git tag `v0.1.4`.

### Planning

- A step that a skill knows will fail is refused while planning, not when it runs: Claude gets the skill's reason and one more try, and if the plan is still refused the task shows that reason (for example "no profile 'warm'; profiles: bright, default"). The same check runs again just before the run, so a file deleted after you approved still fails the run before anything is created.

### Modules

- A skill can need a system tool of its own. If that tool is missing, only that skill is unavailable: the rest of the module keeps working, the planner doesn't offer the skill, and `claudechestra doctor` warns, e.g. `skill audio_mastering.download_track unavailable: missing system tool yt-dlp`. A tool in the module's `[requirements]` still disables the whole module.
- A skill that reaches the network declares its hosts. Each plan step for it shows them (`- **Network:** youtube.com, youtu.be`), so you approve them with the plan, and editing them stops the plan from running. The runner refuses a step whose hosts differ from what the skill declares, and the run log records them. `doctor` and `module list` (and `--json`) list each network skill with its hosts, and each unavailable skill with the missing tool.
- The hosts are declared and approved, not enforced: core can't block a tool's connections yet. It still refuses `curl`, `wget`, `ssh`, `scp` and remote `rsync` by name.
- A step for a skill that isn't available is refused with `unknown, disabled or unavailable skill` (was `unknown or disabled skill`).

### For module authors

- Optional `check(inputs, ctx)` on a skill (`claudechestra.CheckedSkill`): raise `ValueError` with a message for Claude and the owner to refuse the step. `ctx` (`claudechestra.CheckContext`) has the module's `settings`, a read-only `kb` and `exists(path)`, which is true only for an existing file or folder inside `allowed_inputs`. Paths must be absolute: `~` is not expanded, so normalise it in the input model. No file contents, commands or writes; keep it quick. Don't repeat the check in `run`.
- New optional `[[skills]]` keys: `requires = ["yt-dlp"]` (tools only this skill needs) and `network = ["youtube.com", ...]` (lowercase host names, each covering its subdomains; no wildcards, IP addresses, ports or duplicates).
- A module that uses `check` or these keys should require `core = ">=0.1.4,<0.2"`. An older core rejects the new keys (the module is reported invalid), but it would silently skip `check`.

### Upgrading

- No config changes are needed.
- Plans written by 0.1.3 and still waiting for approval keep their hash and run as before.

## 0.1.3 — 2026-12-11

Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading. Install from the git tag `v0.1.3`.

### Modules

- `claudechestra module add SOURCE` installs a module into the core's environment, from GitHub (`github:<owner>/<repo>[@<ref>]`) or a local folder (`path:<dir>`, installed editable). It asks first (`--yes` skips that) and then shows the module's id, version and status and how to enable it.
- `claudechestra module list` shows every installed module with its version, whether it is enabled, disabled or invalid, and its system requirements (`--json` for a list).
- Starter notes: a module that ships a `kb_seed/` folder gets those notes copied into `KB/<module id>/` once, by the daemon at startup, in one `agent:` commit. Notes you delete or edit are never brought back or overwritten. Each seeding is logged as a `module_seeded` event.
- Built-in `notes` module 0.5.0:
  - `notes.list_tags` lists every tag used in `KB/notes/` with its count.
  - `notes.find_untagged` lists the notes that have no tags.
  - `notes.rename_tag` renames a tag in the frontmatter of every note the plan lists, or merges it into a tag the note already has. Only that exact tag changes: nested tags (`project/x` when renaming `project`), inline `#tags` and the rest of the note stay as they are. If a listed note is missing or no longer has the tag, nothing is changed.
  - `notes.write_note` can put the new note in a subfolder of `KB/notes/`, creating it if needed, when the task asks for a folder. Without one it writes to `KB/notes/` as before.

### Running in the background

- `claudechestra service install` installs the launchd agent that runs the daemon at login, replacing the manual `sed`/`launchctl` steps. It runs the installing environment's Python with `--config <absolute path>`, refuses when `doctor` fails (`--force` skips that), and `--print` shows the plist without changing anything. Re-running it is safe and never restarts an unchanged agent. `claudechestra service uninstall` removes it.
- The plist template `deploy/com.claudechestra.core.plist` is gone: the plist is generated in code. An agent installed from the template is replaced by the next `service install`.

### Upgrading

- No config changes are needed.
- If you installed the launchd agent from the old plist template, run `claudechestra service install` once to replace it.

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
