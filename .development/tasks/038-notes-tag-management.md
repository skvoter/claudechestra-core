# 038 — Tag management in the `notes` module

## Context

The owner's todo list (vault `KB/notes/Todo - when I come home.md`, 2026-12-09) starts with "Plan tag-management skills for notes". The vault roadmap (`docs/Roadmap/Notes roadmap.md`, section "Tag management (proposed)") lists candidate skills and their acceptance criteria. On 2026-12-10 the owner chose three skills for the first round: `notes.list_tags`, `notes.find_untagged` and `notes.rename_tag`. Archiving and deleting notes are **not** part of it, because core refuses `destructive` skills and that needs its own decision.

What exists today (module `notes` 0.3.0, built into core, tasks 028, 034 and 035):
- `src/claudechestra/tags.py`: `normalize_tag`, `normalize_tags`, `note_tags(text)` (frontmatter `tags` first, then inline `#tags` outside code fences) and `tag_matches` (a parent matches its nested tags).
- `src/claudechestra/notes/frontmatter.py`: `retag(text, add=, remove=)` round-trips the frontmatter with `ruamel.yaml`. It keeps other keys, comments and the body byte for byte, and keeps each existing tag's spelling.
- `src/claudechestra/notes/skills.py`: `WriteNote`, `FindNotes`, `EditNote`. `EditNote` takes an exact `path` that the planner found with `kb_search`/`kb_read`, so approval shows the exact file it changes.
- `KnowledgeReader.search(query, scope, tags)` returns at most `max_results` (20) notes, and nothing when both the query and the tags are empty. **Nothing can list all notes.**
- Skills see the KB through `ScopedKnowledgeBase` (`runner/context.py`): they read all of `KB/` and write only under `KB/notes/`.
- A `read` skill's message goes to the run log, linked from `## Result` (task 035, open question 2, left as is).

Specs: `../claudechestra-develop/specs/core.md` ("Built-in module", "Knowledge base") and `specs/safety.md` (KB write scope, approval gate).

## Reasoning

**Counting needs every note.** `list_tags` and `find_untagged` have to look at every note, and `search` is capped and needs a query or tags. Options:
- **A. Raise the cap or allow an empty search.** This changes `search`'s meaning for the planner's `kb_search` too. Rejected.
- **B. Add `KnowledgeReader.list_notes(scope)`**, returning every `NoteRef` under a folder with its tags and no cap. **Chosen.** The listing stays read-only, and `ScopedKnowledgeBase` passes it straight through.

**What approval shows for a rename.** Approval must show every file that will change, the same rule `edit_note` follows. Options:
- **A. `rename_tag {old, new}` finds the notes at run time.** Approval would then show only a rule, not the files. Rejected.
- **B. The planner looks the notes up (`kb_search` with `tags=[old]`) and passes their exact `paths`.** At run time the skill checks that each listed note still has the tag. **Chosen.** If any listed note no longer has the tag, or doesn't exist, the step fails and writes nothing (all or nothing, like `edit_note`). Afterwards the step message names any other note under `KB/notes/` that still carries the old tag, so a note the planner missed is visible rather than silent.

**What a rename changes.** Only the frontmatter `tags` list, in place: the old tag is replaced at its position, keeping the order of the others. If the note already has the new tag, the old one is removed and the new one stays once (a merge). The body is never re-encoded.
- Inline `#old` tags in the body are **not** rewritten, because the acceptance criteria say the note text stays unchanged. Instead, the message lists the notes that still have an inline `#old`. [Guess]
- Only the exact tag is renamed: renaming `project` does not touch `project/claudechestra`. [Guess] Obsidian's tag-rename plugins also rename the nested tags; see open question 1.

**Scope.** All three skills work on `KB/notes/` only, which is the folder `notes` owns and the scope of the roadmap's criteria. `list_tags` and `find_untagged` take an optional `scope` so the owner can look at all of `KB/`; `rename_tag` stays inside `KB/notes/` because it writes.

## Implementation

### 1. KB: list every note (core)

- `KnowledgeReader.list_notes(scope: str | None = None) -> list[NoteRef]`: every `.md` note under `KB/<scope>/` (all of `KB/` when `None`), sorted by path, with title and tags. It skips hidden files and folders, as `search` does. If the scope folder is missing, the result is `[]`; a scope outside `KB/` raises `KBPathError`.
- Implement it in `MarkdownKnowledgeBase`, sharing the walk with `search`: extract the existing `os.walk` loop into one private generator, so there is one source for which files count as notes.
- Pass it through in `ScopedKnowledgeBase`, and update every fake implementing `KnowledgeReader`/`KnowledgeBase` (`tests/fakes.py`).
- `list_notes` is **not** a planner tool in this task.

### 2. Frontmatter: rename in place (`notes/frontmatter.py`)

- `rename_tag(text, old: str, new: str) -> str`, both already normalized:
  - Each frontmatter tag whose normalized form equals `old` is replaced by `new` at the same position.
  - If `new` is already there, the old entries are dropped instead.
  - Other keys, comments and the body stay as `retag` leaves them.
  - A note without `old` in its frontmatter raises `ValueError("no frontmatter tag 'old'")`.
- Reuse `_split`, `_load`, `_dump` and `_key`. No new YAML handling.

### 3. Skills (`notes/skills.py`)

**`notes.list_tags`** (risk `read`)
- Inputs: `scope: str | None = "notes"`. `None` means all of `KB/`.
- It counts each tag once per note, using frontmatter and inline tags (`note_tags`). Nested tags are their own entries: `project/claudechestra` and `project` are counted separately.
- Message: `N tags in KB/<scope>/:`, then one line per tag (`- project/claudechestra — 3 notes`), sorted by count descending, then by name. If there are no tags: "No tags found."
- `outputs=[]`.

**`notes.find_untagged`** (risk `read`)
- Inputs: `scope: str | None = "notes"`.
- It lists the notes for which `note_tags` is empty, one per line (`- KB/<path> — <title>`), or "Every note has tags."
- `outputs=[]`.

**`notes.rename_tag`** (risk `write`)
- Inputs:
  - `old: str` and `new: str`, both normalized with `normalize_tag`. They must differ, and neither may be empty.
  - `paths: list[str]` (1-50 items), each validated like `EditNoteInputs.path` (under `notes/`, `.md`, no `..`). Duplicates are removed.
- Description, written for the planner: find the notes with `kb_search` (`tags=[old]`) first and pass every exact path; only frontmatter tags change; the exact tag only, nested tags untouched; the note text is unchanged.
- `preview`: `outputs=["KB/<path>" for each path]`, so the plan lists every note it will change.
- `run`:
  - Read every listed note.
  - Apply `rename_tag` to each one in memory. On the first failure (missing note, no frontmatter tag `old`, unreadable frontmatter), raise an error that names the note, and write nothing.
  - Then write each note whose text changed.
  - Then call `ctx.kb.list_notes("notes")` and report:
    - other notes that still carry `old` (frontmatter or inline): "not in this step: …"
    - listed notes that still have an inline `#old`.
  - `outputs` are the written notes.
- Add all three to `notes/claudechestra.toml` and bump the module `version` to `0.4.0`.

### Tests to write first

Use real `MarkdownKnowledgeBase` and `ScopedKnowledgeBase` on `tmp_path`, as in `tests/notes/test_edit_note.py`.

KB (`tests/vault/test_kb.py`):
- `list_notes` returns every note with tags and no cap (25 notes and a 20 cap still give all 25).
- It skips hidden files and folders and non-`.md` files.
- It works with a scope, gives `[]` for a missing scope, and raises `KBPathError` for `../x`.
- It is sorted by path.

Frontmatter (`tests/notes/test_frontmatter.py`):
- A rename keeps the tag's position and the other keys and comments.
- A rename into an existing tag merges (the new tag appears once).
- `tags: a b` scalar form.
- The body is unchanged byte for byte, including an inline `#old`.
- A missing tag raises `ValueError`.
- A nested sibling (`project/other`) is untouched when renaming `project/claudechestra`.
- The parent `project` is untouched by a rename of `project/x`, and the other way round.

Skills (`tests/notes/test_tag_skills.py`):
- `list_tags`:
  - Counts across frontmatter and inline tags, one per note.
  - Sorted by count, then by name.
  - `scope=None` includes `KB/personal/`.
  - Empty KB gives "No tags found."
  - Risk `read`; no file changes (compare the vault tree before and after).
- `find_untagged`:
  - Lists only notes without any tag; a note with only an inline tag is tagged.
  - "Every note has tags." when there are none.
  - Read-only.
- `rename_tag`:
  - Renames in all listed notes, and `outputs` lists them.
  - All or nothing: a listed note without the tag fails the step and no note changes.
  - A missing note fails the same way.
  - Notes that weren't listed are never written, and the message names them when they still have the tag.
  - The message names inline `#old` occurrences.
  - Validation refuses `old == new`, an invalid tag, a path outside `notes/`, and more than 50 paths.
  - `preview` outputs equal `run` outputs when every note has the tag.
- `test_module.py`: the manifest lists six skills and version 0.4.0.
- e2e (`tests/e2e/test_lifecycle.py`, stubbed planner): a `rename_tag` step over two notes is committed in the agent commit, touching only those two notes.

## Acceptance criteria

- The roadmap's "Tag management" criteria hold:
  - `list_tags` gives every tag in `KB/notes/` with its count, sorted by count.
  - `rename_tag` renames the tag in every listed note; a note that already has the new tag ends up with it once; the note text is unchanged; the plan lists every note it will change.
  - `find_untagged` lists the notes with no tags.
  - Renaming `project/claudechestra` does not touch `project/other`.
- Live check on `claudechestra-vault-test` with the real planner:
  - "Which tags do my notes use?" plans one `notes.list_tags` step, and its run log shows the counts.
  - "Rename tag ideas to idea" plans one `notes.rename_tag` step listing the exact notes, after a `kb_search`.
- Specs are updated in a companion PR in `claudechestra-develop` (branch `core-038-notes-tag-management`):
  - `core.md`: the three skills, `KnowledgeReader.list_notes`, module 0.4.0.
  - `decisions.md`: the `[Guess]` items below.
- `make check` passes.
- Work in a separate git worktree. The real-vault daemon runs from this checkout (`uv run claudechestra run --config ~/.config/claudechestra/config.vault.toml`), so switching branches here changes the code it runs.

## Out of scope

- Archiving or deleting notes, and cleaning up the test notes (needs a `destructive` decision).
- `notes.suggest_tags` (needs an LLM inside a skill, decision #5).
- Rewriting inline `#tags` and renaming nested tags.
- Showing `read` results in the task note instead of the run log.
- A tag-conventions note in the KB (the owner writes that).

## Open questions

1. **Nested and inline tags in a rename.** Should `rename_tag project proj` also rename `project/claudechestra` to `proj/claudechestra`, and should it rewrite inline `#project` in the body? Recommended: not in this task. Both change more than the plan shows, and the owner's notes use frontmatter tags. Revisit if the owner asks.
2. **The 20-result cap in `kb_search`.** A tag on more than 20 notes cannot be listed in one plan. Recommended: accept it for now, since the vault has fewer than 10 notes. The step message names the notes that were missed, and a second task picks them up.
