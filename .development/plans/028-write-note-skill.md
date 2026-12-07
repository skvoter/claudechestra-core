# Plan 028 — Built-in `notes` module with a `notes.write_note` skill

## Summary

Ship a module inside the core package, `claudechestra.notes`, registered through the core's own `claudechestra.modules` entry point. It has one skill, `notes.write_note`, which creates `KB/notes/<title>.md` from a title and a body and refuses to overwrite an existing note. The loader, registry, runner, path jail, `ScopedKnowledgeBase` and `VaultSync` don't change. The module is opt-in through `enabled_modules`. It exists so the full flow can be checked live with the real planner against `claudechestra-vault-test`.

## Steps

1. **Skill unit tests (red).** Add `tests/notes/__init__.py` and `tests/notes/test_write_note.py` (tests 1–6 below). They fail on import because `claudechestra.notes` doesn't exist yet.
2. **Skill (green).** Add `src/claudechestra/notes/__init__.py` and `src/claudechestra/notes/skills.py`, with `note_filename`, `WriteNoteInputs` and `WriteNote`.
3. **Module tests (red).** Add `tests/notes/test_module.py` (tests 7–8). They fail because there's no `notes` entry point and no manifest.
4. **Manifest and entry point (green).** Add `src/claudechestra/notes/claudechestra.toml`, add the `[project.entry-points."claudechestra.modules"]` table to `pyproject.toml`, then run `make install` (`uv sync`) so the entry point is registered.
5. **E2e scenario (red, then green).** Add `NOTES` to `tests/rundeps.py`, wire it into the e2e fixture, and add a "Note" branch to `make_plan` plus a new test (test 9). It should pass without new src code. If it fails, that is a real finding, and I stop to update the plan.
6. **Wheel check.** `uv build`, then confirm that `claudechestra/notes/claudechestra.toml` is in the wheel and `notes = claudechestra.notes:module` is in `entry_points.txt`. Remove `dist/` afterwards (`make clean`).
7. **Specs** (`claudechestra-develop`, on a branch `028-write-note-skill` there, with its own PR, as earlier tasks did for spec changes): update `core.md`, `module-contract.md` and `roadmap.md`.
8. **Verify.** Run `make check`, then coverage with `uv run pytest --cov=claudechestra --cov-report=term-missing`. `src/claudechestra/notes/` must reach 100%.
9. **Live check** against `claudechestra-vault-test` (see below), then the PR.

Commits: (1–2) skill, (3–4) module registration, (5) e2e, plan file first in its own commit.

## Files touched

New:
- `src/claudechestra/notes/__init__.py`: `module = ModuleRef(package="claudechestra.notes")`.
- `src/claudechestra/notes/claudechestra.toml`: the manifest from the task (id `notes`, `core = ">=0.2,<0.3"`, one skill `write_note`, risk `write`, no requirements and no settings).
- `src/claudechestra/notes/skills.py`:
  - `FORBIDDEN: str`, the characters removed from titles: `/ \ : * ? " < > | # ^ [ ]`.
  - `note_filename(title: str) -> str`: pure. Removes forbidden and control characters, collapses whitespace, strips, strips leading dots, and appends `.md`. It returns `".md"` when nothing is left. The validator rejects that case, so callers never see it.
  - `WriteNoteInputs(BaseModel)`: frozen, `extra="forbid"`. Fields: `title: str` (`min_length=1`, `max_length=100`) and `body: str` (`min_length=1`), with planner-facing descriptions. A `field_validator("title")` raises when the file name stem is empty.
  - `WriteNote`: `name = "notes.write_note"`, `risk = "write"`, `inputs = WriteNoteInputs`, and a planner-facing `description`.
    - `preview(inputs, output_dir)` returns `StepPreview(outputs=["KB/notes/<file>"], commands=[])`.
    - `run(ctx, inputs)` does the following:
      1. It calls `ctx.kb.read("notes/<file>")`. If that succeeds, it raises `FileExistsError`. If it raises `FileNotFoundError`, it goes on.
      2. It writes `ctx.kb.write("notes/<file>", body.rstrip() + "\n")`.
      3. It returns `SkillResult(outputs=["KB/notes/<file>"], message="Wrote KB/notes/<file>")`.
- `tests/notes/__init__.py`, `tests/notes/test_write_note.py`, `tests/notes/test_module.py`.

Changed:
- `pyproject.toml`: entry point table.
- `tests/rundeps.py`: `NOTES = EntryPoint(name="notes", value="claudechestra.notes:module", group=ENTRY_POINT_GROUP)`.
- `tests/e2e/conftest.py`: the fixture enables `["fake", "ops", "notes"]` with `entry_points=[FAKE, OPS, NOTES]`. `make_plan` handles the title "Note" with one step, `notes.write_note` (`title="Live check"`, `body="Hello from the agent."`, outputs `["KB/notes/Live check.md"]`, risk `write`).
- `tests/e2e/test_lifecycle.py`: a new section, `test_write_note_is_committed_to_kb`.

No Protocol, model, loader, registry, runner or vault code changes.

## Tests first

All without mocks. The skill tests use a real `MarkdownKnowledgeBase(tmp_path)` wrapped in `ScopedKnowledgeBase(kb, "notes")` and a real `StepContext`. Its files and commands come from `JailedFiles(PathJail([], out))` and `CommandHelper(...)`, as in `tests/runner/test_context.py`. If a small `make_ctx` helper there is reusable, I'll lift it into `tests/fakes.py` instead of copying it.

`tests/notes/test_write_note.py`:
1. `test_writes_note_under_kb_notes`: run with `title="Shopping list"`, `body="- milk\n\n\n"`. Asserts `KB/notes/Shopping list.md` == `"- milk\n"`, `kb.touched_paths() == ["KB/notes/Shopping list.md"]`, result outputs `["KB/notes/Shopping list.md"]`, and nothing written to the output dir.
2. `test_note_filename` (parametrized):
   - `"a/b:c?"` becomes `"abc.md"`.
   - `"  Two   words "` becomes `"Two words.md"`.
   - `"..hidden"` becomes `"hidden.md"`.
   - `"Tab\there"` becomes `"Tab here.md"`.
   - `"line\x00break"` becomes `"linebreak.md"`.
   - `"Mixed Case"` keeps case and spaces.
3. `test_invalid_inputs_rejected` (parametrized): `{"title": "", ...}`, a 101-character title, `{"title": "///"}`, `{"title": " . "}`, `{"body": ""}` and an unknown field. Each raises `ValidationError`.
4. `test_existing_note_is_not_overwritten`: pre-write `notes/Keep.md` with `"owner\n"`. `run` raises `FileExistsError` naming `KB/notes/Keep.md`. The file is unchanged, and the run adds nothing to `touched_paths`.
5. `test_preview_matches_run`: `preview(...).outputs == run(...).outputs`, and `commands == []`.
6. `test_skill_identity`: `name == "notes.write_note"`, `risk == "write"`, `inputs is WriteNoteInputs`, and `description` mentions `KB/notes/`.

`tests/notes/test_module.py`:
7. `test_builtin_module_loads_enabled`: takes the entry point named `notes` from `discover()` (asserting it exists). `load_modules([ep], claudechestra.__version__, CoreConfig(vault=tmp_path, enabled_modules=["notes"]), env={})` reports `state == "enabled"`, `problems == ()` and skill names `["notes.write_note"]`. Using the real `__version__` is what catches a core bump that forgets the manifest range.
8. `test_builtin_module_is_opt_in`: the same load without `notes` enabled reports `disabled` with `"not listed in enabled_modules"`.

`tests/e2e/test_lifecycle.py`:
9. `test_write_note_is_committed_to_kb`:
   - The phone pushes an inbox note titled "Note". A cycle runs, and the task is `planned` with `notes.write_note` in the plan.
   - The phone approves it. A cycle runs, and the task is `done`.
   - The phone sees `KB/notes/Live check.md` == `"Hello from the agent.\n"`.
   - `assert_agent_commits_clean(e2e, {"notes"})` holds and includes `KB/notes/Live check.md`. That checks that the agent touched only `Agent/` and `KB/notes/` and never force-pushed.

No markers needed. Everything runs offline.

## Spec updates (`claudechestra-develop`)

- `specs/core.md`: a new "Built-in module" section after "Package layout" (content as in the task), and `notes/` added to the package layout tree.
- `specs/module-contract.md`: one line under "Lifecycle in the core" saying the core may ship built-in modules that follow this same contract. They are discovered through the core's own entry point and enabled like any module.
- `specs/roadmap.md`: one line under Phase 1/1b saying the live check uses the built-in `notes` module (task 028).

## Live check (manual)

1. Write a scratch config in the session scratchpad. It points `vault` at `claudechestra-vault-test`, uses a scratch `state_dir` and `output_root`, and sets `enabled_modules = ["notes"]`.
2. Run `claudechestra doctor --config <it>`: `notes` should show as enabled.
3. You reword `live-check.md` (or add an inbox note), e.g. "Write a note titled 'Live check' saying the flow works", and set it back to `new`.
4. Run `claudechestra run --once --config <it>`. The real planner (Keychain key) proposes `notes.write_note`.
5. You approve it on the phone.
6. Run `run --once` again. Check that `KB/notes/Live check.md` is on the vault-test remote.

This needs your Keychain API key and your phone approval, so I'll pause and ask before step 3.

## Risks and [Guess]es

- [Guess] The manifest's `name = "claudechestra-core"` (the distribution that ships it) and its own `version = "0.1.0"`, separate from the core version.
- [Guess] `core = ">=0.2,<0.3"`. Test 7 fails on a core minor bump until the range is updated, which is the point.
- [Guess] A title of only dots and spaces (e.g. `" . "`) is invalid, like `"///"`.
- [Guess] Control characters (`\x00`–`\x1f`, `\x7f`) are removed. Tabs and newlines count as whitespace and collapse to a space first.
- [Guess] The body is stored as given except trailing whitespace, which becomes a single `\n`. No frontmatter and no heading, per the task.
- [Guess] The output path is reported vault-relative (`KB/notes/...`), unlike the existing absolute output-dir paths. `plan_render` only prints outputs as code spans, so nothing depends on them being absolute.
- Risk: hatchling's wheel must include the `.toml` inside the package. Its default includes all non-ignored files under `packages`, and step 6 checks this.
- Risk: the existence check, then the write, is a race. The KB already accepts this ("only the owner and this process write to the vault"), so it's not new.
- Risk: `FileNotFoundError` is the only "missing" signal from `MarkdownKnowledgeBase.read`. A future `KnowledgeBase` implementation might raise something else. That's acceptable for now, and the Protocol doesn't specify it.

## Open questions for the reviewer

- For the specs PR in `claudechestra-develop`: a separate branch and PR there, linked from the core PR, or a direct commit? (Plan: a branch and PR.)
- Should the live check run as part of this task, needing you for the phone approval, or be left as a follow-up you do yourself?
