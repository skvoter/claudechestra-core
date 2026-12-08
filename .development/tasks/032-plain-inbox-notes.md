# 032 — Pick up plain inbox notes without frontmatter

## Context

The owner wants to drop any note into `Agent/Inbox/` (phone or desktop) and have it treated as a request: picked up, planned, approved, run. Today a note must start with the task frontmatter (`status: new`, `created: ...`) or it is ignored. A real note from the owner, `Agent/Inbox/init.md`, held only one line of text:

```
tell me what skills do you have a tell me about yourself
```

Every poll logged this warning, and the note stayed in the Inbox:

```
claudechestra.vault.store: skipping unreadable note Agent/Inbox/init.md: note has no frontmatter
```

How it works now:

- `MarkdownTaskStore.poll()` (`src/claudechestra/vault/store.py`) parses each inbox note with `note.parse_note`. On `NoteFormatError`, `_parse_or_skip` logs a warning, records a `SkippedNote` and leaves the note where it is.
- `note._frontmatter_bounds` (`src/claudechestra/vault/note.py`) raises `NoteFormatError("note has no frontmatter")` when the first line is not `---`.
- `Task.status` and `Task.created` are required (`src/claudechestra/models.py`).
- The template `Agent/Templates/task.md` has the frontmatter, but writing a note on the phone without the template is the common case. The Telegram `/new <text>` command (`../specs/modules/telegram.md`) also wants to create notes from plain text.

Specs: `../specs/task-lifecycle.md` (Vault, folder rules, task note format). Related: 019 (only committed inbox notes are picked up), 025 (held task edits).

## Reasoning

A note with no frontmatter in the Inbox can only mean a request from the owner. There is nothing else in that folder. The agent can supply the two required fields itself: `status: new` and `created` (now, from the store's clock).

Where to add the frontmatter:

- **On pickup, while moving the note to `Agent/Tasks/` (chosen).** The store already rewrites the note's location at this point and reports both paths as touched. Writing the frontmatter into the moved note at the same time keeps it to one step and one commit. The owner's original text is already in git history, because only committed inbox notes are picked up (019).
- In place in the Inbox, with pickup on the next poll: costs two cycles and an extra commit, and the agent would edit a file in the owner's folder. Rejected.
- Make `parse_note` accept notes without frontmatter (defaulting `status`/`created`): every reader and writer would then have to handle a note whose fields aren't on disk, and `set_fields` on such a note would need to create the block. It also weakens the check for task notes in `Agent/Tasks/`, where missing frontmatter really is an error. Rejected.

Only "no frontmatter at all" counts as a plain note. A note that starts with `---` but has bad YAML, an unclosed block or invalid fields is still an owner mistake: it stays skipped with a warning, as it does today. Guessing at the owner's intent there could run something they didn't mean.

`created` comes from the store's injected clock, not from the git commit time or the file mtime. The store stays git-unaware (019), and the clock is already injected and faked in tests. [Guess]

## Implementation

### Files

```
src/claudechestra/vault/note.py     # has_frontmatter, add_frontmatter
src/claudechestra/vault/store.py    # poll picks up plain inbox notes
tests/vault/test_note.py
tests/vault/test_store.py
tests/vault/test_inbox_pickup.py    # end to end with a real git vault
../specs/task-lifecycle.md          # in claudechestra-develop: folder rules + note format
```

### `note.has_frontmatter(text: str) -> bool`

True when the first line (BOM stripped, trailing whitespace ignored) is `---`. Uses the same check as `_frontmatter_bounds`, so the two can't disagree: refactor `_frontmatter_bounds` to call it.

### `note.add_frontmatter(text: str, *, created: datetime) -> str`

Pure. Returns `text` with this block in front of it:

```
---
status: new
created: 2026-12-09T12:00
---
```

- `created` is written as `YYYY-MM-DDTHH:MM`, the template's format, with no seconds and no UTC offset. [Guess] It is the clock's local wall time: an aware datetime is converted to local time first (`astimezone()`).
- Keeps the note's line endings: if `text` uses CRLF (`_newline`), the block does too.
- A leading BOM is dropped. The rest of `text` is kept byte for byte.
- Raises `ValueError` if `text` already has frontmatter (caller bug).
- The result must parse with `parse_note` to a `Task` with `status=new`, `created` as given (to the minute), the body from the owner's text, and the title from the first `# ` heading, or else the file name (existing rule).

### `MarkdownTaskStore.poll()` change

For each inbox note, before parsing:

1. If `note.has_frontmatter(text)` is false:
   - If the note is blank (only whitespace), skip it silently and leave it in place: there is nothing to plan. [Guess]
   - If `is_committed(rel)` is false, leave it in place and log at debug level ("waits until the owner commits it"), the same as for other inbox notes. No warning and no `SkippedNote`.
   - Otherwise pick it up: write `note.add_frontmatter(text, created=self._clock())` to `Agent/Tasks/<name>.md`, using the existing clash rule (`-2`, `-3`, ...), with the same atomic write (temp file + rename) as `_write`. Then remove the inbox file. Touch both paths. Log at info level, e.g. `inbox note Agent/Inbox/init.md had no frontmatter; picked up as Agent/Tasks/init.md`.
2. Otherwise, the current logic is unchanged (parse, and move only `status: new`).

Pick the next free target name once and share it between `_move` and the new write. Don't duplicate the clash loop.

The new task in `Agent/Tasks/` is then returned by the same `poll()`. It is in `touched` (agent-written), so `_settled` accepts it without a commit.

`MarkdownTaskReader` (monitoring) is unchanged: a plain note waiting uncommitted in the Inbox is still listed as skipped there. See Out of scope.

### Tests to write first

`test_note.py`:
- `has_frontmatter`: true for `---\n...`, for a BOM before `---`, and for `--- \n`. False for plain text, for an empty string, and for `# Title\n---\n`.
- `add_frontmatter` on `"tell me about yourself\n"` gives a note that `parse_note("Agent/Tasks/init.md", ...)` reads as `status=new`, `created` equal to the given time (minute precision), body `"tell me about yourself"`, title `"init"`.
- With a `# Title` line, the title comes from the heading.
- CRLF input gives a CRLF frontmatter block. A BOM is dropped. The original text follows the block unchanged.
- An aware `created` in another time zone is written as local wall time.
- Raises `ValueError` on text that already has frontmatter.

`test_store.py`:
- Reproduce the report: `put(vault, "Agent/Inbox/init.md", "tell me what skills do you have\n")`, then `poll()` returns one task `Agent/Tasks/init.md` with `status=new` and `created == NOW`. The inbox file is gone, `touched_paths()` lists both paths, and `skipped` is empty.
- The written note on disk starts with the frontmatter block and ends with the owner's text unchanged.
- Clash: with `Agent/Tasks/init.md` already present, the plain note becomes `Agent/Tasks/init-2.md`. Nothing is overwritten.
- An uncommitted plain note stays in the Inbox, is not touched or returned, and is not in `skipped`. It is picked up once the predicate turns true.
- A blank plain note (`"\n  \n"`) stays in the Inbox, is not touched, and is not in `skipped`.
- Change `test_corrupt_inbox_note_stays_in_inbox` to use a note with broken YAML frontmatter (`"---\nstatus: [\n---\n"`) instead of `"no frontmatter\n"`: that still stays and is skipped. Add a case for unclosed frontmatter as well.
- An inbox note with valid frontmatter but `status: planned` still stays put (unchanged behaviour, guard against regressions).

`test_inbox_pickup.py` (real temp git vault, `VaultSync.is_committed`):
- The owner commits a plain note in the "mac" clone. The next poll moves it with frontmatter added, and `VaultSync.commit(store.touched_paths(), ...)` commits the removal and the new note as `agent`.
- A plain note pushed from the "phone" clone and pulled is picked up on the first poll.

## Acceptance criteria

- All tests above pass, and the reproduction test fails before the change.
- A plain committed inbox note becomes a `new` task in `Agent/Tasks/` in one poll and then flows through planning like any other task.
- No `skipping unreadable note ... no frontmatter` warning for inbox notes any more. Broken frontmatter still warns.
- `make check` passes. Coverage of the changed code in `note.py` and `store.py` stays at 100%.
- `../specs/task-lifecycle.md` updated in the same PR:
  - Folder rules: an inbox note with no frontmatter is picked up as a request, with `status: new` and `created` (pickup time) added. Broken frontmatter still stays in the Inbox.
  - Task note format: the frontmatter is optional for notes the owner writes in the Inbox, and the template is a convenience.
- PR into `develop`, listing the `[Guess]` items above.

## Out of scope

- A better title for plain notes than the file name (e.g. the first line of the text, or a planner-written title). The file name rule stays.
- `MarkdownTaskReader` / monitoring showing waiting plain inbox notes as pending requests instead of skipped.
- Telegram `/new` writing plain notes (a later module task can rely on this).
- Inbox notes in subfolders, or non-`.md` files.

## Open questions

- Should the planner be told that a task came from a plain note (e.g. so it can ask for missing inputs)? Recommendation: no. The body is the request either way.
- Should `created` use the commit time of the owner's note instead of pickup time? It is more accurate when the agent was offline for a while, but it makes the store git-aware or adds a second injected predicate. Recommendation: pickup time now. Revisit if the archive or the reports need the real creation time.
