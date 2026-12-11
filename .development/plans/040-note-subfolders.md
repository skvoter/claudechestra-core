# Plan 040 — Write notes into subfolders of `KB/notes/`

## Summary

`notes.write_note` gets an optional `folder` input, relative to `KB/notes/`. With it, the note is written to `KB/notes/<folder>/<title>.md`, and the KB write creates the folder if it is missing. The planner is told to set `folder` only when the task asks for a folder. Folder names are cleaned like titles and limited to 3 levels. A folder that already exists with different capitalisation fails the step without writing. Module `notes` 0.4.0 → 0.5.0.

There is no change to the KB, the runner, the planner or safety: `MarkdownKnowledgeBase.write` already creates parent folders, and `ScopedKnowledgeBase` already allows any depth under `KB/notes/`.

Work happens in the worktree `../claudechestra-core-040`, because the real-vault daemon runs from the main checkout.

## Steps

1. **`clean_name`** (refactor, green before and after)
   - Extract the body of `note_filename` into `clean_name(text) -> str`: remove `FORBIDDEN` characters, collapse whitespace, strip leading dots.
   - `note_filename(title)` becomes `f"{clean_name(title)}.md"`. The existing `test_note_filename` cases pin the behaviour.
2. **`WriteNoteInputs.folder`**
   - `folder: str = ""`, with the planner-facing description from the task: set it ONLY when the task explicitly asks for a folder; the folder is created if missing; copy an existing folder's name exactly from a `kb_search` path.
   - The `_clean_folder` validator:
     - splits on `/` and drops empty parts (leading, trailing and doubled slashes);
     - cleans each part with `clean_name`;
     - fails if a part cleans to empty (this covers `.`, `..` and parts of only forbidden characters), if there are more than `MAX_FOLDER_DEPTH = 3` parts, or if the first part is `KB` or `notes` (case-insensitive: "folder is relative to KB/notes/");
     - returns the parts joined with `/`, or `""`.
   - `\` is in `FORBIDDEN`, so it is removed and never acts as a separator.
3. **Path**
   - `_kb_path(inputs)` gives `notes/<folder>/<file>`, or `notes/<file>` when `folder` is empty.
   - `preview` is unchanged, so it shows the full path.
4. **`WriteNote.run`**
   - When `folder` is set, collect the existing folders: every ancestor folder under `notes/` of each `ctx.kb.list_notes(FOLDER)` path.
   - Check each level of `notes/<folder>` (`notes/a`, `notes/a/b`, …). If an existing folder matches it case-insensitively but not exactly, raise `ValueError(f"folder exists as 'KB/<existing>/'; nothing written")`. This runs before the existing-note check, so nothing is read or written past it.
   - The rest is unchanged: an existing note gives `FileExistsError`; tags go into frontmatter; one `kb.write`.
   - Message: `Wrote KB/<path>`, plus ` (new folder KB/notes/<folder>/)` when `notes/<folder>` was not among the existing folders.
   - The skill `description` says it writes in `KB/notes/` "or in a subfolder the task asks for, created if missing".
5. **Manifest**
   - `notes/claudechestra.toml`: version `0.5.0`; description mentions subfolders.
   - Update the module docstring line for `write_note`.
6. **e2e**
   - A new stub title `"Folder note"` in `tests/e2e/conftest.py: make_plan`: `write_note` with `folder="music projects"`.
   - The test checks that the agent commit adds only `KB/notes/music projects/Folder check.md`.
7. **Specs** (companion PR in `claudechestra-develop`, branch `core-040-note-subfolders`)
   - `core.md`: the `notes.write_note` line gets the `folder` input, its rules and the case-clash failure, and module 0.5.0.
   - `decisions.md`: the guesses below, in the "Guesses" list next to the 038/039 entries.
8. **Vault roadmap** (`claudechestra-vault`, `docs/Roadmap/Notes roadmap.md`)
   - Under "`notes.write_note` (built)", add the subfolder acceptance lines and a Done item "(core task 040)".
   - Committed after the PR is merged, so the roadmap never claims something that isn't merged. In this session I only report the change; see open question 2.

## Files touched

- `src/claudechestra/notes/skills.py`: `clean_name` (new), `note_filename` (uses it), `MAX_FOLDER_DEPTH`, `WriteNoteInputs.folder` + validator, `_kb_path`, `WriteNote.description`/`run`, module docstring.
- `src/claudechestra/notes/claudechestra.toml`: version, description.
- `tests/notes/test_write_note.py`: new tests.
- `tests/notes/test_module.py`: version 0.5.0.
- `tests/e2e/conftest.py`, `tests/e2e/test_lifecycle.py`: the "Folder note" stub and test.
- `../claudechestra-develop/specs/core.md`, `specs/decisions.md` (separate repo, separate PR).

No Protocol, interface or dependency changes.

## Tests first

All tests use the real `MarkdownKnowledgeBase` and `ScopedKnowledgeBase` through the existing `tests/notes/env.py: Env`. No mocks.

`tests/notes/test_write_note.py`:
- `clean_name`:
  - It agrees with `note_filename` on the existing title cases (`note_filename(t) == clean_name(t) + ".md"`).
- Folder validation, parametrized:
  - `"music projects"` → `"music projects"`, `"a/b/c"` → `"a/b/c"`, `"/a//b/"` → `"a/b"`, `"a:b"` → `"ab"`, `".hidden"` → `"hidden"`, `"  x  "` → `"x"`, `""` and `"/"` → `""`.
  - Refused: `"a/b/c/d"`, `".."`, `"."`, `"a/../b"`, `"a/*?/b"`, `"notes/x"`, `"Notes/x"`, `"KB/x"`, `"kb"`.
  - The `notes/x` refusal message says "relative to KB/notes/".
- Run:
  - A missing folder is created. The note is at `notes/music projects/T.md`, `touched_paths` is that one file, and the message has "new folder KB/notes/music projects/".
  - With an existing folder (a note already in it), the note is written and the message has no "new folder".
  - A nested `a/b`, where `a` already exists, is new: the message names `KB/notes/a/b/`.
  - A note that already exists in the folder gives `FileExistsError`, and the note is unchanged.
  - A case-only clash at the first level (`Music Projects` vs existing `music projects/`) gives `ValueError` naming `KB/notes/music projects/`. Nothing is written: `touched_paths` is unchanged and the vault tree is the same before and after.
  - A case-only clash at a deeper level (`a/Sub` vs existing `a/sub/`) fails the same way.
  - The same title in two folders gives two notes, without a clash.
  - Tags with a folder: the frontmatter is written as before.
  - `preview` outputs equal `run` outputs, with a folder.
- Schema:
  - The `folder` description contains "only when" (case-insensitive) and "KB/notes/", so the planner guidance can't be dropped silently.
- Identity:
  - `skill.description` mentions subfolders.

`tests/notes/test_module.py`: version 0.5.0.

e2e `tests/e2e/test_lifecycle.py::test_write_note_in_folder_is_committed`, with the stubbed planner:
- The run ends DONE.
- `KB/notes/music projects/Folder check.md` exists on the phone clone.
- The KB paths of the agent commits are exactly that file.

Every test is run and seen failing before its code is written.

## Spec updates

- `specs/core.md`, the built-in `notes` module, `notes.write_note` line:
  - The optional `folder` (relative to `KB/notes/`, created if missing, set only when the task asks).
  - The rules: cleaned like titles, at most 3 levels, a leading `KB`/`notes` refused, a case-only clash with an existing folder fails without writing.
  - Module 0.5.0.
- `specs/decisions.md` "Guesses": the three [Guess] items below.
- `specs/safety.md`: no change. Writes stay under `KB/notes/`, and that is already stated for any depth.

## Risks and [Guess]es

- [Guess] At most 3 folder levels.
- [Guess] A first segment `KB` or `notes` is refused, not stripped.
- [Guess] A case-only clash with an existing folder fails the step, rather than reusing the existing spelling.
- [Guess] Existing folders are those holding at least one note, taken from `list_notes`. An empty folder on disk (not in git) is not seen, so a case clash with an empty folder is not caught. On a case-insensitive volume the note would then land in the empty folder's spelling on disk, under a path git records with the requested spelling. This is rare: the agent never creates empty folders, and git does not sync them.
- Risk: the planner sets `folder` without being asked. The only control is the input description; the live check on `claudechestra-vault-test` covers it.

## Open questions for the reviewer

1. **Live check.** Should I run the live checks against `claudechestra-vault-test` with the real planner (needs the API key in the test config) before opening the PR, or leave them for you after merge, as with earlier tasks?
2. **Vault roadmap.** Should I edit `docs/Roadmap/Notes roadmap.md` in `claudechestra-vault` once the PR is merged, or leave the roadmap to you?
