# 033 — Day folders and numbered names for task notes

## Context

Task 032 lets the owner drop any note into `Agent/Inbox/`. On pickup the note keeps its inbox file name: `Agent/Inbox/init.md` becomes `Agent/Tasks/init.md`. Over time `Agent/Tasks/` and `Agent/Archive/` turn into one flat list of owner-chosen names (`init.md`, `init-2.md`, `todo.md`, ...). These names don't sort, say nothing about the request, and don't show when a task came in.

The owner wants:

- Task notes grouped by the **date of pickup**, in day folders.
- Each task note named `<number>-<created time>-<short slug>.md`, with a number that increases across the vault and a short slug that **Claude writes**.
- The inbox file name dropped completely.
- Plans to stay where they are today, in the `## Plan` section of the task note. There are no separate plan files, so naming and grouping the task note covers the plan. Run logs (`Agent/Logs/<run_id>.md`) are unchanged.

How it works now:

- `MarkdownTaskStore.poll()` (`src/claudechestra/vault/store.py`) moves a committed `status: new` inbox note to `Agent/Tasks/<same name>` with `_move`. From 032, it writes a plain note to `Agent/Tasks/<same name>` with frontmatter added. Both use `_free_target` for the `-2`, `-3` clash rule.
- `archive()` moves finished notes to `Agent/Archive/<same name>`.
- `_list_notes` lists `*.md` directly in a folder. Subfolders are ignored.
- `checked_note_path` only accepts `<folder>/<name>.md`. Subfolders are refused, and this is the path-safety check for untrusted ids from monitoring URLs.
- `MarkdownTaskReader` (used by claudechestra-monitoring) lists and reads through the same helpers. Monitoring's route is already `/tasks/{task_id:path}`, so ids with an extra folder level reach the reader unchanged.
- The planner calls Claude through `MessagesClient` / `AnthropicMessages` (`src/claudechestra/planner/claude.py`). The API key comes from the Keychain (`make_claude_planner`), and the model from `CoreConfig.planner_model`.
- The run id format is `20261205-2110-a3f9` (`ids.new_run_id`).
- The real vault has no task notes yet (`Agent/Tasks/` and `Agent/Archive/` hold only `.gitkeep`).

Specs: `../specs/task-lifecycle.md` (Vault, folder rules), `../specs/core.md` (interfaces, configuration), `../specs/safety.md` (path checks). Related: 007 (store), 019 (committed inbox notes), 023 (reader), 032 (plain inbox notes).

## Reasoning

### Layout and name

```
Agent/Tasks/2026-12-09/0007-20261209-1210-skills-and-intro.md
Agent/Tasks/2026-12-09/0008-20261209-1432-master-beat-042.md
Agent/Tasks/2026-12-10/0009-20261210-0905-backup-photos.md
Agent/Archive/2026-12-09/0007-20261209-1210-skills-and-intro.md
```

- **The day folder is the pickup date** (`YYYY-MM-DD`, local, from the store's clock), as the owner asked. Archiving keeps the note's day folder, so a task stays in the same group for its whole life, and Archive is grouped the same way.
- **Number:** zero-padded to 4 digits, growing past 9999 without breaking. It is one more than the highest number on any task note in `Agent/Tasks/` and `Agent/Archive/` (all day folders). The vault itself is the counter, so there is no state file to keep in sync. Notes created on two machines can't race, because only the Mac daemon picks up notes.
- **Created time:** the note's `created` field as `YYYYMMDD-HHMM`, the same format as the run id. For a plain note (032) that is the pickup time. For a templated note it is what the owner wrote.
- **Slug:** at most 5 words, `[a-z0-9]` joined by `-`, at most 40 characters.

### Who writes the slug

The owner chose **Claude**. Pickup happens before planning, so this is a separate small request. Its design follows from the safety and reliability rules:

- A new `TaskNamer` Protocol is injected into the store, like `is_committed`. The store stays free of API code. Tests use a fake namer.
- `ClaudeNamer` is the default. It makes one Messages API call with a short prompt (the note's title and body) and asks for the slug as plain text. It uses a small, cheap model, `namer_model`, a new config key defaulting to `claude-haiku-5-5` [Guess], and a short timeout.
- **Core always cleans the result** with a pure `slugify`. Claude's output never reaches a path unchecked: path safety stays in core (CLAUDE.md, Architecture).
- **Fallback:** if the call fails (no key, network, timeout, refusal) or the cleaned slug is empty, the store uses `slugify(title)`. For a plain note whose title is the inbox file name, it uses `slugify` of the first words of the body. Pickup never waits on the API, and a task is never stuck in the Inbox because naming failed. The fallback is logged at WARNING.

Options considered:

- Deterministic slug only (title or first words). No API call, but the owner chose Claude.
- Let the planner return the slug and rename the note after planning. This saves a call, but the note would change its id mid-cycle, after the run id, run log and commit message already refer to it. Rejected.
- A counter file in `state_dir`. It can drift from the vault (restore, new machine), and the vault already holds the numbers. Rejected.

### Old flat notes

Notes directly in `Agent/Tasks/` or `Agent/Archive/` (the 007–032 layout) are still listed, read and archived. Archiving a flat note puts it in a day folder named after its file mtime. Nothing is renamed or migrated: the real vault has none, and the cost is one extra folder level in the listing. [Guess]

## Implementation

### Files

```
src/claudechestra/ids.py               # slugify, task_note_name, next_task_number (pure)
src/claudechestra/interfaces.py        # TaskNamer Protocol
src/claudechestra/naming.py            # ClaudeNamer (adapter), make_claude_namer   [new]
src/claudechestra/vault/store.py       # day folders, new names, namer, two-level listing and ids
src/claudechestra/config.py            # namer_model
src/claudechestra/daemon.py            # wire ClaudeNamer (DaemonDeps.namer for tests)
tests/test_ids.py
tests/test_naming.py                   # [new]
tests/fakes.py                         # FakeNamer
tests/vault/test_store.py
tests/vault/test_reader.py
tests/vault/test_inbox_pickup.py
tests/test_config.py, tests/test_daemon.py
../specs/task-lifecycle.md, ../specs/core.md   # in claudechestra-develop
```

The module placement (`naming.py` next to `planner/`, or inside it) is for the plan to settle. Keep the API boundary in one place: reuse `MessagesClient`/`AnthropicMessages` if a call without tools fits it. Otherwise add one small Protocol beside it.

### Pure functions (`ids.py`)

- `slugify(text: str, *, max_words: int = 5, max_len: int = 40) -> str`
  - Lowercases, folds accents to ASCII (`unicodedata` NFKD), and keeps `[a-z0-9]+` runs as words. It joins up to `max_words` words with `-`, then cuts at a word boundary within `max_len`.
  - Returns `""` when nothing is left. The caller falls back.
- `task_note_name(number: int, created: datetime, slug: str) -> str`: returns `f"{number:04d}-{created:%Y%m%d-%H%M}-{slug}.md"`.
- `next_task_number(names: Iterable[str]) -> int`: one more than the highest leading `^\d+-` number among the names, or 1 if there are none. Names without a number prefix (legacy, `.gitkeep`) are ignored.

### `TaskNamer` (`interfaces.py`)

```python
class TaskNamer(Protocol):
    """Suggests a short slug for a new task; the store cleans it and falls back on failure."""

    def suggest_slug(self, title: str, body: str) -> str: ...
```

The store catches any exception from `suggest_slug` and falls back, so the Protocol doesn't need its own error type. [Guess]

### `ClaudeNamer`

- `ClaudeNamer(client, model)`, with a `make_claude_namer(secrets, model)` factory, following `make_claude_planner`. With no API key, the factory still returns a namer that always raises, so the daemon starts and every pickup uses the fallback. One WARNING at startup. [Guess]
- The prompt asks for 2–5 lowercase English words that describe the request, as plain text only. The title and body are sent as data, not as instructions, with the body cut to its first 2000 characters.
- Short `max_tokens` (e.g. 32) and a short timeout (e.g. 15 s) [Guess]. Returns the text of the first text block.

### Store changes (`vault/store.py`)

- `MarkdownTaskStore(vault, clock, *, is_committed, namer: TaskNamer)`. `namer` is required, the same as `is_committed`.
- **Pickup** (both paths, plain and templated):
  1. Read the task (for a plain note, the text with frontmatter added).
  2. `slug = slugify(namer.suggest_slug(title, body))`. On an exception or an empty slug, fall back as described in Reasoning and log WARNING. If that is empty too, use `"task"`.
  3. `number = next_task_number(<names of all notes under Agent/Tasks and Agent/Archive, all levels>)`.
  4. Target: `Agent/Tasks/<pickup date>/<task_note_name(number, task.created, slug)>`. Keep `_free_target`'s clash rule as a safety net.
  5. Templated notes are still moved with `os.rename`. The text is unchanged, only the location and name change. Plain notes are written atomically and the inbox file is removed (032). Touch both paths.
  6. The INFO log line names both paths.
  - The namer is called only for committed notes that are about to be picked up, never for waiting or skipped ones, and never twice for the same note in one poll.
- **Listing:** `_list_notes(vault, folder)` for `Agent/Tasks` and `Agent/Archive` returns notes directly in the folder, then notes in subfolders whose name matches `^\d{4}-\d{2}-\d{2}$`, sorted by path. Other subfolders are ignored. Inbox listing is unchanged: top level only.
- **Archive:** `Agent/Tasks/<day>/<name>` goes to `Agent/Archive/<day>/<name>`. A flat legacy note goes to `Agent/Archive/<mtime day>/<name>`.
- **Ids:** `checked_note_path` accepts `<folder>/<name>.md` and `<folder>/<YYYY-MM-DD>/<name>.md`. The day part must match the date regex exactly. All existing refusals still apply (`..`, hidden names, backslashes, symlinks resolving outside the folder), and the resolved parent must be the folder or a day folder directly under it. `TaskIdError` messages name both forms.
- **Empty day folders:** a day folder left empty after archiving is removed. It holds no files, so git never tracked it. [Guess]
- `MarkdownTaskReader` gets the two-level listing and id check for free, through the shared helpers.

### Config and wiring

- `CoreConfig.namer_model: str = "claude-haiku-5-5"` [Guess].
- `daemon.py` builds the namer from `deps.namer` or `make_claude_namer(deps.secrets, config.namer_model)` and passes it to the store. `DaemonDeps.namer: TaskNamer | None = None`, the same as `planner`.
- `doctor` is unchanged: `Agent/Tasks` must still exist.

### Tests to write first

No mocks. Use `FakeNamer` in `tests/fakes.py`, which returns a fixed slug, raises on demand and records calls. Use a fake `MessagesClient` for `ClaudeNamer`, following the planner tests.

`test_ids.py`:
- `slugify` cases:
  - `"Tell me what skills you have"` → `"tell-me-what-skills-you"`.
  - Accents: `"Café Tour"` → `"cafe-tour"`.
  - Punctuation, emoji and newlines are dropped.
  - Max words and max length are honoured, with the cut at a word boundary.
  - `"!!!"` → `""`.
  - Path tricks: `"../../etc/passwd"` → `"etc-passwd"`.
- `task_note_name(7, datetime(2026,12,9,12,10), "skills-and-intro")` == `"0007-20261209-1210-skills-and-intro.md"`. Number 12345 is not truncated.
- `next_task_number`: empty → 1. `["0003-...", "0010-...", "init.md", ".gitkeep"]` → 11. Unpadded and long numbers work.

`test_naming.py`:
- `ClaudeNamer` sends the configured model, a short `max_tokens` and the title and body, and returns the reply text.
- Body longer than 2000 characters is cut.
- The no-key factory gives a namer that raises.

`test_store.py`:
- **Reproduce the request:** plain `Agent/Inbox/init.md` with `NOW = 2026-12-20 12:00` and `FakeNamer("skills-and-intro")`. The note becomes `Agent/Tasks/2026-12-20/0001-20261220-1200-skills-and-intro.md`, `init` appears nowhere in the new path, and `touched_paths()` lists both paths.
- **Templated note:** the `created` in its frontmatter (2026-12-05 21:10) is used in the name, the pickup date for the folder, and its text is unchanged.
- **Numbering:** with notes `0004-...` in Archive and `0009-...` in a Tasks day folder, the next pickup is `0010`. Two notes picked up in one poll get consecutive numbers, in inbox sort order.
- **Unsafe slug:** the namer returns `"../../x y"` and the note lands at `.../0001-...-x-y.md` inside the day folder.
- **Namer failure:** the namer raises, so the slug comes from the title, with a WARNING. For a plain note with no heading, it comes from the first words of the body. An unusable body (`"???"`) gives `task`.
- **When the namer is called:** not for uncommitted, blank, skipped or non-`new` inbox notes.
- **Listing:** notes in day folders are polled and returned. Notes in a non-date subfolder (`Agent/Tasks/misc/x.md`) are ignored. Legacy flat notes in `Agent/Tasks/` still work.
- **Archive:** a dated note keeps its day folder, the emptied day folder is removed, and a legacy flat note goes to its mtime day.
- **Ids:**
  - `get("Agent/Tasks/2026-12-20/0001-....md")` works.
  - Refused: `Agent/Tasks/2026-12-20/sub/x.md`, `Agent/Tasks/notadate/x.md`, `Agent/Tasks/2026-12-20/../x.md`, and a symlinked day folder pointing outside.
- Update existing tests that assert flat `Agent/Tasks/<inbox name>` targets.

`test_reader.py`: lists and reads notes in day folders of Tasks and Archive, and refuses the same bad ids.

`test_inbox_pickup.py` (real git clones): a committed plain note and a phone note end up under `Agent/Tasks/<day>/<number>-...` and commit cleanly as `agent`.

`test_config.py`: `namer_model` default, and it can be overridden.

`test_daemon.py`: the store gets the namer from `DaemonDeps.namer`.

## Acceptance criteria

- All tests above pass, and the reproduction test fails before the change.
- A picked-up note never keeps its inbox file name. It lives at `Agent/Tasks/<pickup day>/<NNNN>-<YYYYMMDD-HHMM>-<slug>.md`, and archiving keeps the day folder.
- A Claude failure never blocks pickup: the fallback slug is used and logged.
- No path built from a Claude reply or an untrusted id escapes `Agent/Tasks/` or `Agent/Archive/`, and tests cover it.
- Monitoring keeps working with the new ids through `MarkdownTaskReader`. Its `{task_id:path}` route already accepts them, so check `claudechestra-monitoring`'s tests still pass against this branch.
- `make check` passes, and coverage of changed code stays at 100%.
- Specs updated in a companion PR in claudechestra-develop:
  - `task-lifecycle.md`: the vault tree, the folder rules (day folders, name format, numbering, slug and fallback, archive) and the inbox name not being kept.
  - `core.md`: `TaskNamer` and the `namer_model` config key.
- PR into `develop`, listing every `[Guess]`.

## Out of scope

- Moving plans out of the task note. Plans stay in `## Plan`, as the owner decided.
- Grouping or renaming run logs (`Agent/Logs/`).
- Migrating existing flat task notes. The vault has none, and flat notes keep working.
- Renaming a task after re-planning, or when the owner edits the title.
- Monitoring UI changes (e.g. grouping by day in the dashboard).

## Open questions

- Model and timeout for the namer: `claude-haiku-5-5` and 15 s are guesses. The cost is one small call per new task.
- Should `next_task_number` also count numbers that only exist in git history (a deleted task note), so a number is never reused? Recommendation: no. Deleting task notes is not part of the workflow.
