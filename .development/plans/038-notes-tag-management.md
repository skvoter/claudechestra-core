# Plan 038 — Tag management in the `notes` module

## Summary

Add three skills to the built-in `notes` module (0.3.0 → 0.4.0):
- `notes.list_tags` (read): tag counts.
- `notes.find_untagged` (read): notes with no tags.
- `notes.rename_tag` (write): rename a frontmatter tag in the exact notes the planner listed, all or nothing.

To count over every note, the KB gets an uncapped `list_notes(scope)`. To rename in place, `notes/frontmatter.py` gets `rename_tag`. No planner, runner or safety change.

Work happens in the worktree `../claudechestra-core-038`, because the real-vault daemon runs from the main checkout.

## Steps

1. **KB `list_notes`**
   - Add `list_notes(scope: str | None = None) -> list[NoteRef]` to the `KnowledgeReader` Protocol (and so to `KnowledgeBase`).
   - In `MarkdownKnowledgeBase`, extract the `os.walk` loop from `search` into a private generator `_notes(start, root)` that yields `(rel_path, text)`. Both `search` and `list_notes` use it, so there is one rule for which files are notes.
   - `list_notes` behaviour:
     - sorted by path;
     - no cap;
     - a missing scope folder gives `[]`;
     - a scope outside `KB/` raises `KBPathError` (via `_resolve`).
   - Pass it through in `ScopedKnowledgeBase`.
   - Add it to `tests/fakes.py: FakeKnowledgeReader` and to `tests/test_interfaces.py: EmptyKnowledgeBase`.
2. **`frontmatter.rename_tag(text, old, new)`**
   - Replace in place, in the frontmatter `tags` only.
   - Merge when `new` is already present.
   - Raise `ValueError` when `old` isn't a frontmatter tag.
   - The body is never touched.
   - Reuse `_split`, `_load`, `_dump`, `_tags_of` and `_key`.
3. **`notes.list_tags` and `notes.find_untagged`**
   - Inputs: `scope: str | None = "notes"`.
   - Both are pure formatting over `ctx.kb.list_notes(scope)`. Each note's `NoteRef.tags` already comes from `note_tags`, so it covers frontmatter and inline tags.
   - Message formats as in the task:
     - `N tags in KB/<scope>/:` / `- tag — k notes`, or "No tags found.";
     - `- KB/<path> — <title>`, or "Every note has tags.".
   - For `scope=None` the header says `KB/`.
4. **`notes.rename_tag`**
   - Inputs:
     - `old`, `new`: normalized; must differ and not be empty;
     - `paths`: 1-50 items, each validated like `EditNoteInputs.path` (shared helper `_check_note_path`), deduplicated in order.
   - `preview` lists `KB/<path>` for each path.
   - `run`:
     - Read all listed notes and rename in memory. The first error fails with `ValueError`/`FileNotFoundError` naming the note, and nothing is written.
     - Write the notes that changed.
     - Then `list_notes("notes")` to report:
       - notes not in the step that still carry `old`;
       - listed notes that still have an inline `#old`.
   - `outputs` are the notes written.
5. **Manifest** → six skills, version `0.4.0`.
6. **e2e**: a stubbed-planner `rename_tag` step over two notes commits exactly those two.
7. **Specs (companion PR in `claudechestra-develop`, branch `core-038-notes-tag-management`)**
   - `core.md`: the three skills, `KnowledgeReader.list_notes`, module 0.4.0.
   - `decisions.md`: the guesses below.

## Files touched

- `src/claudechestra/interfaces.py`: `KnowledgeReader.list_notes`.
- `src/claudechestra/vault/kb.py`: `_notes` walker, `list_notes`.
- `src/claudechestra/runner/context.py`: `ScopedKnowledgeBase.list_notes`.
- `src/claudechestra/notes/frontmatter.py`: `rename_tag`.
- `src/claudechestra/notes/skills.py`:
  - `ListTags` / `ListTagsInputs`
  - `FindUntagged` / `FindUntaggedInputs`
  - `RenameTag` / `RenameTagInputs`
  - `_check_note_path` (shared with `EditNoteInputs`)
  - module docstring
- `src/claudechestra/notes/claudechestra.toml`.
- Tests:
  - `tests/fakes.py`, `tests/test_interfaces.py`, `tests/vault/test_kb.py`, `tests/runner/test_context.py`
  - `tests/notes/test_frontmatter.py` (new, or extend the existing frontmatter tests if they live elsewhere)
  - `tests/notes/test_tag_skills.py` (new)
  - `tests/notes/test_module.py`, `tests/e2e/test_lifecycle.py`

## Tests first

All tests use the real `MarkdownKnowledgeBase` and `ScopedKnowledgeBase` on `tmp_path` (`tests/notes/env.py`), with no mocks.

- **KB**
  - 25 notes with `max_results=20` → all 25 listed.
  - Hidden files and folders and non-`.md` files are skipped.
  - Scope; missing scope → `[]`; `../x` → `KBPathError`.
  - Sorted by path; tags filled.
  - `ScopedKnowledgeBase.list_notes` passes through.
- **frontmatter**
  - Position kept; other keys and comments kept.
  - Merge into an existing tag.
  - Scalar `tags: a b`.
  - Body byte for byte (with an inline `#old`).
  - Missing → `ValueError`.
  - `project/other` untouched when renaming `project/claudechestra`.
  - Parent and child are independent.
- **list_tags**
  - Frontmatter and inline counted once per note.
  - Sorted by count descending, then name.
  - `scope=None` includes `KB/personal/`.
  - Empty → "No tags found.".
  - Risk `read`; the vault tree is byte-identical before and after.
- **find_untagged**
  - A note with only an inline tag counts as tagged.
  - "Every note has tags.".
  - Read-only.
- **rename_tag**
  - Renames in all listed notes, and `outputs` lists them.
  - A listed note without the tag → step fails, no note changed.
  - A missing note → fails, no change.
  - An unlisted note with the tag is untouched and named in the message.
  - Inline `#old` is reported.
  - Validation: `old == new` (after normalization), invalid tag, path outside `notes/`, 51 paths.
  - `preview` outputs equal `run` outputs.
- **module**: six skills in order, version 0.4.0.
- **e2e**: the agent commit touches only the two renamed notes.

## Risks and [Guess]es

- [Guess] Only frontmatter tags are renamed. Inline `#old` is left and reported.
- [Guess] Only the exact tag is renamed. Nested tags are untouched both ways.
- [Guess] `list_tags`/`find_untagged` default to `scope="notes"`; `scope=None` means all of `KB/`.
- [Guess] `paths` is capped at 50.
- [Guess] `outputs` of `rename_tag` are the notes actually written. Every listed note must have the tag, so in practice they are all written.
- `list_notes` is added to `KnowledgeReader` (as the task says), so the planner's reader also has it, though the planner doesn't use it. This keeps one read-only Protocol rather than adding a third.
- Risk: `kb_search` returns up to 20 hits, so a tag on more than 20 notes cannot go in one plan. The step message names the notes left out (open question 2 in the task; accepted for now).

## Open questions for the reviewer

None blocking. Task open questions 1 (nested and inline renames) and 2 (the 20-hit cap) are taken as recommended there.
