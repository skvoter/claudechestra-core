# 028 — Built-in `notes` module with a `notes.write_note` skill

## Context

The owner wants to exercise the whole flow live, with the real Claude planner, against `claudechestra-vault-test`: a task note on the phone goes `new -> planned -> approved -> running -> done`, and something visible lands in the vault. Today that is impossible without installing a module. The core ships no skills, so the live check stops at planning: `claudechestra-vault-test/Agent/Tasks/live-check.md` shows `PlanningError: no enabled skills: enable a module to plan tasks`. The e2e test (`tests/e2e/test_lifecycle.py`) covers the loop, but only with the test-only `fake` module and a stubbed planner.

Phase 2's first real module (`audio-mastering`) needs `ffmpeg`, input folders and a module repo, which is too much for a smoke test. A skill that only writes a markdown note into the KB needs no system tool, no settings and no input files. It touches the planner, approval gate, runner child process, scoped KB write, agent commit and push.

Relevant code and specs:
- Module loading: `src/claudechestra/modules/loader.py` (`discover()` reads the `claudechestra.modules` entry point group; `_load_one` validates the manifest and skills). Spec: `../claudechestra-develop/specs/module-contract.md`.
- KB writes: skills get `ScopedKnowledgeBase` (`src/claudechestra/runner/context.py`), which allows writes only under `KB/<module id>/`. `MarkdownKnowledgeBase.write` (`src/claudechestra/vault/kb.py`) accepts only `.md`, writes atomically and records `touched_paths()`. `VaultSync.commit(kb_paths=...)` (`src/claudechestra/vault/git.py`) accepts `KB/<folder>/...md`. Spec: `../claudechestra-develop/specs/core.md` (Knowledge base bullets) and `safety.md` ("Skills write to the KB only under `KB/<module id>/`").
- Runner: a skill that raises fails its step and the run (`runner/local.py`), with nothing else to do.
- Module ids match `^[a-z][a-z0-9_]*$` (`modules/manifest.py`).

Constraint decided with the owner (2026-12-08): notes go to **`KB/notes/`** (lowercase, the module id), so the existing "`KB/<module id>/` only" rule stays as is. `KB/Notes/` would have needed a manifest `kb_dir` or a core special case; both were rejected for now.

## Reasoning

Options considered:
- **A separate `claudechestra-notes` module repo.** Follows the contract to the letter, but adds a repo, CI and an install step only to get a smoke-test skill. Rejected.
- **A hardcoded core skill outside the module system** (registered directly in `SkillRegistry`). Would bypass manifest validation, enablement and the module-scoped KB, and add a second way for skills to exist. Rejected.
- **A built-in module shipped inside the core package**, registered through the core's own `claudechestra.modules` entry point. The loader treats it like any installed module: manifest validated, core range checked, opt-in through `enabled_modules`, KB writes scoped to `KB/notes/`. No new code path in the loader, registry or runner. **Chosen.**

Being opt-in keeps the rule that the planner only sees skills from enabled modules. A vault that doesn't list `notes` behaves as before. `doctor` and `module list` show `notes` as `disabled` ("not listed in enabled_modules").

## Implementation

### Layout

```
src/claudechestra/notes/
  __init__.py          # module = ModuleRef(package="claudechestra.notes")  (no settings model)
  claudechestra.toml   # manifest
  skills.py            # WriteNote, WriteNoteInputs
```

`pyproject.toml`:

```toml
[project.entry-points."claudechestra.modules"]
notes = "claudechestra.notes:module"
```

(`uv sync` re-installs the project so the entry point is registered.)

Manifest:

```toml
[module]
id = "notes"
name = "claudechestra-core"
version = "0.1.0"
core = ">=0.2,<0.3"
description = "Built-in: write markdown notes into the vault KB (KB/notes/)"

[[skills]]
name = "write_note"
entry = "claudechestra.notes.skills:WriteNote"
risk = "write"
```

No `[requirements]` and no `[settings]`. The skill gets `RawSettings`, which it ignores.

### Skill `notes.write_note`

- `risk = "write"`.
- `description` is written for the planner. It says what the skill does: "Create a new markdown note in the knowledge base at `KB/notes/<title>.md` with the given body." It also says what the skill doesn't do: it never overwrites or edits an existing note, writes nowhere else and runs no commands.
- `WriteNoteInputs` (pydantic, frozen, `extra="forbid"`), with field descriptions for the planner:
  - `title: str`: becomes the file name. 1–100 characters.
  - `body: str`: the note's markdown content. At least 1 character.
  - A validator rejects a `title` whose file name (below) comes out empty, so the planner gets a validation error and its one retry.
- File name from `title`:
  1. Remove `/ \ : * ? " < > | # ^ [ ]` and control characters.
  2. Collapse whitespace to single spaces, then strip.
  3. Strip leading dots.
  4. Append `.md`.

  Case and spaces are kept, so Obsidian shows the title as the note name. The function is pure (`note_filename(title) -> str`) and is used by both `preview` and `run`.
- Note text: `body` with trailing whitespace stripped, plus one `\n`. No frontmatter and no extra heading: the KB's `_title` falls back to the file stem, which is the title.
- `preview(inputs, output_dir)`: `StepPreview(outputs=["KB/notes/<file>"], commands=[])`. Pure.
- `run(ctx, inputs)`:
  1. If `ctx.kb.read("notes/<file>")` succeeds, raise `FileExistsError("note already exists: KB/notes/<file>")`. The owner's notes are never overwritten. A missing note (`FileNotFoundError`) is the normal case.
  2. Otherwise `ctx.kb.write("notes/<file>", text)` and return `SkillResult(outputs=["KB/notes/<file>"], message="Wrote KB/notes/<file>")`.
  3. Nothing is written to the output dir, and no commands are run.

### Tests first

No mocks: a real `MarkdownKnowledgeBase` on `tmp_path` wrapped in `ScopedKnowledgeBase(kb, "notes")`, inside a `StepContext` built from the existing fakes in `tests/fakes.py` where they fit.

`tests/notes/test_write_note.py`:
1. Writes `KB/notes/<title>.md` with the body, ending in one newline. `kb.touched_paths()` lists it.
2. `note_filename`, parametrized: forbidden characters removed, whitespace collapsed, leading dots stripped, case and spaces kept.
3. Inputs: an empty title, an over-long title and a title of only forbidden characters (e.g. `"///"`) fail validation. An empty body fails too, and so does an unknown field.
4. An existing note raises `FileExistsError` and leaves the file unchanged.
5. `preview` outputs equal `run` outputs; `preview.commands == []`.
6. The skill satisfies the loader's checks: name `notes.write_note`, risk `write`, inputs a `BaseModel`.

`tests/modules/test_loader.py` (or a new `tests/notes/test_module.py`):
7. `discover()` includes an entry point named `notes`. Loading it with `enabled_modules=["notes"]` gives state `enabled` and the skill `notes.write_note`. This test also fails if a core version bump falls outside the manifest's `core` range, which guards the range against drift.
8. Loaded without `notes` in `enabled_modules`, it is `disabled` with "not listed in enabled_modules".

`tests/e2e/test_lifecycle.py`:
9. A new scenario. The stubbed planner proposes `notes.write_note` (with the `notes` entry point added to the e2e deps and `enabled_modules`). After approval and a cycle, the task is `done`, `KB/notes/<title>.md` is committed by the agent and pushed to the bare remote, and the commit touches only `Agent/` and `KB/notes/`.

See them fail, then implement.

### Specs, in the same PR (`claudechestra-develop`)

- `specs/core.md`: add a short "Built-in module" section with the following content. The core ships the `notes` module (`claudechestra.notes`). It is registered through the core's own entry point and loaded like any module. It is opt-in through `enabled_modules`. It has one skill, `notes.write_note`, which writes new notes under `KB/notes/` and never overwrites them. It exists so the full flow can be checked live without installing a module. Its `core` range is bumped with the core's minor version.
- `specs/module-contract.md`: one line saying the core may ship built-in modules that follow the same contract.
- `specs/roadmap.md`: note it under Phase 1/1b live checks.

### Live check (manual, not part of `make check`)

Use a config pointing at `claudechestra-vault-test` (never the real vault) with `enabled_modules = ["notes"]`. Add a task note asking the agent to write a note. The real planner proposes `notes.write_note`. Approve it from the phone. The note appears in `KB/notes/` on the remote. Record the steps and outcome in the PR description.

## Acceptance criteria

- Tests 1–9 pass; existing tests still pass.
- `make check` passes; `src/claudechestra/notes/` has 100% coverage.
- `uv build` produces a wheel that contains `claudechestra/notes/claudechestra.toml` and the `notes` entry point.
- `claudechestra doctor` against a config without `notes` shows it `disabled` and still exits 0 when everything else is fine. With `notes` enabled, it shows it enabled.
- The live check above succeeded, and the PR description records it.
- The spec changes listed above are made in `claudechestra-develop`.

## Out of scope

- Writing anywhere other than `KB/notes/`, including `KB/Notes/`. A manifest `kb_dir` setting is a later decision.
- Editing, appending to or deleting notes. Frontmatter, tags or links.
- Enabling `notes` by default.
- Any change to the path jail, `ScopedKnowledgeBase` or `VaultSync`.

## Open questions

- On macOS, `KB/notes/` and an existing `KB/Notes/` folder are the same directory on disk, but git sees two paths. The test vault has neither, so this doesn't block the task. If the real vault ever gets a `KB/Notes/` folder, decide then whether to rename it or add `kb_dir`.
- The manifest's `core` range has to be bumped with each core minor version. Test 7 catches a missed bump. Should the release task template (026) list this step too?
