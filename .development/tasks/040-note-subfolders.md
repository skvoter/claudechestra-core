# 040 — Write notes into subfolders of `KB/notes/`

## Context

On 2026-12-10 the owner sent vault task 0008 ("Music projects folder and Dizaster Cutz mixtape note"). It asked to create a folder `music projects` inside `KB/notes/` and a note in it. The planner planned no steps: `notes.write_note` always writes `KB/notes/<title>.md` and strips `/` from the title, so it cannot put a note in a subfolder. The note was then made by hand from a Claude Code session (vault commit `e28e08a`, `KB/notes/music projects/Dizaster Cutz mixtape.md`).

The owner wants the `notes` module to put a new note in a subfolder, creating the folder if needed, **only when the task asks for a folder**. A task that names no folder keeps writing to `KB/notes/` as today.

What exists today (module `notes` 0.4.0, built into core; tasks 028, 034, 035, 038):
- `notes.write_note` (`src/claudechestra/notes/skills.py`): `WriteNoteInputs` has `title`, `body` and `tags`. `note_filename(title)` removes `FORBIDDEN` characters (including `/` and `\`), collapses whitespace and strips leading dots. `_kb_path` is always `notes/<file name>`. An existing note is never overwritten.
- The rest of the module already handles subfolders:
  - `MarkdownKnowledgeBase.write` (`vault/kb.py`) creates parent folders (`mkdir(parents=True, exist_ok=True)`).
  - `ScopedKnowledgeBase.write` (`runner/context.py`) allows any path under `KB/notes/`, at any depth.
  - `_check_note_path` (used by `edit_note` and `rename_tag`) accepts `notes/<sub>/<name>.md`.
  - `search` and `list_notes` walk subfolders and skip hidden ones.
- The planner has no folder listing. It sees existing folders only in the paths `kb_search` returns.
- Specs: `../claudechestra-develop/specs/core.md` ("Built-in module": the `notes.write_note` line) and `specs/safety.md` (KB writes only under `KB/<module id>/`). Vault roadmap: `docs/Roadmap/Notes roadmap.md`, section "`notes.write_note` (built)".

## Reasoning

**Where the folder goes.** Options:
- **A. Allow `/` in `title`** (`"music projects/Dizaster Cutz mixtape"`). This mixes two things in one field, and a `/` in an ordinary title, such as "Q1/Q2 plan", would silently create a folder. Rejected.
- **B. A separate `notes.create_folder` skill.** Git does not keep empty folders, so the folder would vanish from the vault until a note lands in it, and it costs two steps for one request. Rejected.
- **C. An optional `folder` input on `write_note`**, relative to `KB/notes/`. The folder is created by the write if it is missing. **Chosen.** The plan's Outputs show the full path, so the owner sees the folder before approving.

**"Only when asked."** The input's description tells the planner to set `folder` only when the task names a folder, and never to file a note into a folder on its own judgement, even when one fits the topic. The default stays `KB/notes/`. This is model guidance, not something code can enforce, so the live check covers it.

**Folder names.** Each segment of `folder` (split on `/`) is cleaned with the same rule as titles (`FORBIDDEN` characters removed, whitespace collapsed, leading dots stripped), so file names and folder names follow one rule. A segment that ends up empty fails validation, which also rejects `..` and `.`. At most 3 levels deep. [Guess]
- A first segment of `KB` or `notes` is refused with "folder is relative to KB/notes/", because it almost always means the planner repeated the base path (`notes/music projects` would otherwise create `KB/notes/notes/music projects/`). [Guess]

**Reusing an existing folder with different capitalisation.** The vault is on a case-insensitive macOS volume and is synced through git, which is case-sensitive. Writing `Music Projects/x.md` next to an existing `music projects/` lands in the existing folder on disk, but would be committed under a path git sees as different. Options:
- **A. Silently reuse the existing spelling at run time.** The output would then differ from the approved plan. Rejected.
- **B. Fail the step, naming the existing folder, and write nothing.** **Chosen.** The approved plan stays exactly what runs. The owner re-runs with the right spelling, and the planner is told to copy folder names exactly from `kb_search` paths, so this should be rare.

Existing folders are taken from `ctx.kb.list_notes("notes")` paths, which needs no Protocol change. A folder with no notes in it is not in git and is ignored.

## Implementation

### 1. Folder input (`notes/skills.py`)

- Extract the cleaning of a name from `note_filename` into `clean_name(text) -> str`, the single source for both. `note_filename(title)` becomes `clean_name(title) + ".md"`.
- `WriteNoteInputs.folder: str = ""`.
  - Description, written for the planner: "Subfolder of KB/notes/ to put the note in, e.g. 'music projects' or 'projects/claudechestra'; created if missing. Set it ONLY when the task explicitly asks for a folder; otherwise leave it empty and the note goes to KB/notes/. To use an existing folder, copy its name exactly from a kb_search path."
  - A validator splits on `/`, drops empty parts from leading, trailing and doubled slashes, cleans each segment with `clean_name`, and joins with `/`. It fails if a segment cleans to empty, if there are more than `MAX_FOLDER_DEPTH = 3` segments, or if the first segment is `KB` or `notes` (case-insensitive).
- `_kb_path(inputs)` is `notes/<folder>/<file name>`, or `notes/<file name>` when `folder` is empty.
- `preview` is unchanged: `outputs=[f"KB/{_kb_path(inputs)}"]`.

### 2. Run (`WriteNote.run`)

- Before writing, if `folder` is set:
  - Collect the existing folders under `KB/notes/` from `ctx.kb.list_notes(FOLDER)`: every parent path of each note.
  - If an existing folder equals `notes/<folder>` case-insensitively but not exactly, raise `ValueError("folder exists as 'KB/notes/<existing>/'; nothing written")`.
- The existing-note check and the write stay as they are. `kb.write` creates the folder.
- Message: `Wrote KB/<path>`, plus ` (new folder KB/notes/<folder>/)` when the folder did not exist before.
- Update the skill `description`: it creates a new note in `KB/notes/` "or in a subfolder the task asks for, created if missing". It still never overwrites or edits a note.
- Bump the module `version` in `notes/claudechestra.toml` to `0.5.0` and update its `description`.

### Tests to write first

Use real `MarkdownKnowledgeBase` and `ScopedKnowledgeBase` on `tmp_path`, as `tests/notes/test_write_note.py` does today.

Inputs (`tests/notes/test_write_note.py`):
- No `folder` gives `KB/notes/<title>.md`, exactly as before (existing tests pass unchanged).
- `folder="music projects"` gives `KB/notes/music projects/<title>.md`.
- Nested `a/b/c` is accepted, and `a/b/c/d` is refused (depth).
- Leading, trailing and doubled slashes are dropped: `/a//b/` becomes `a/b`.
- Cleaning per segment: `a:b` becomes `ab`, and `.hidden` becomes `hidden`.
- `..`, `.`, `a/../b` and a segment of only forbidden characters are refused.
- `notes/x`, `KB/x` and `Notes/x` are refused with the "relative to KB/notes/" message.
- `clean_name` and `note_filename` agree on titles (existing `note_filename` cases unchanged).

Run:
- A missing folder is created and the note is written in it. The message says "new folder".
- With an existing folder, the note is written and the message has no "new folder".
- A note that already exists in the folder fails, and the note is unchanged.
- A case-only clash (`Music Projects` while `music projects/` exists with a note) fails, names the existing folder, and writes nothing (compare the vault tree before and after).
- The same title in two different folders gives two notes, without a clash.
- `preview` outputs equal `run` outputs.

Module and e2e:
- `tests/notes/test_module.py`: version 0.5.0.
- `tests/e2e/test_lifecycle.py`, with the stubbed planner: a `write_note` step with `folder` is committed in the agent commit, adding only `KB/notes/<folder>/<title>.md`.

## Acceptance criteria

- `write_note` with `folder` creates the note under `KB/notes/<folder>/`, creating the folder if needed. Without `folder` it behaves exactly as before.
- Nothing is written outside `KB/notes/`. A folder that escapes it, is hidden, is too deep or repeats the base path is refused at validation, so the run fails before anything is created.
- A case-only clash with an existing folder fails the step without writing.
- Live check on `claudechestra-vault-test` with the real planner:
  - The text of vault task 0008 ("Create a new folder `music projects` inside `KB/notes/` and in it a note called 'Dizaster Cutz mixtape' with sections Tracklist, Progress, Folder layout, Notes") plans one `notes.write_note` step whose Outputs show `KB/notes/music projects/Dizaster Cutz mixtape.md`. Approving it creates the folder and the note, and the change is committed and pushed.
  - "Write a note 'Mixdown checklist' about …", with a `music projects/` folder in the test vault, plans a note at `KB/notes/Mixdown checklist.md`, not in the folder.
  - "Add a note 'Track ideas' to my music projects folder" uses the existing `music projects` spelling.
- Specs are updated in a companion PR in `claudechestra-develop` (branch `core-040-note-subfolders`):
  - `core.md`: the `notes.write_note` line (the `folder` input, the folder rules and the case-clash failure), module 0.5.0.
  - `decisions.md`: the `[Guess]` items below.
- The vault `docs/Roadmap/Notes roadmap.md` gets acceptance lines for subfolders under "`notes.write_note`", ticked once merged.
- `make check` passes.
- Work in a separate git worktree. The real-vault daemon runs from this checkout, so switching branches here changes the code it runs.

## Out of scope

- Moving or renaming an existing note into a folder (needs a move skill, and a decision on deleting the old file).
- Creating empty folders, and renaming or deleting folders.
- A planner tool that lists folders (`kb_search` paths are enough for now; see open question 2).
- Folders outside `KB/notes/` (safety rule: writes only under `KB/<module id>/`).
- Putting notes in folders automatically by topic or tags.

## Open questions

1. **Defaults marked [Guess].** A maximum depth of 3, refusing a first segment `KB`/`notes`, and failing on a case-only clash rather than reusing the existing spelling. Recommended as written. Say if you would rather the step reuse the existing folder's spelling.
2. **Finding existing folders while planning.** The planner learns folder names only from `kb_search` results, which need a query or tags and are capped at 20. For "put it in my music projects folder", searching for "music projects" should usually find a note in it. Recommended: no new planner tool now. Add `kb_folders` later if live use shows the planner guessing folder names.
