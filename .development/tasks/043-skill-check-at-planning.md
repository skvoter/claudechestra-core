# 043: Refuse bad step inputs at planning (`Skill.check`)

## Context

A skill can only validate its inputs with its pydantic model, and a model validator cannot see the module's settings, the KB or the file system. So a step that is sure to fail still reaches the owner as a plan, gets approved on the phone, and fails only when it runs.

The first module needs more than that (`claudechestra-audio-mastering`, tasks 002, 005-009):
- `audio_mastering.master_track` must refuse a bounce outside its own `allowed_inputs` setting (`~/Music/Bounces`), a `.logicx` path, or a file that doesn't exist. The owner's vault roadmap asks for "refused at planning"; the owner chose a core hook for it on 2026-12-11 instead of refusing at run start.
- `audio_mastering.master_by_reference` must fail at planning when the named profile doesn't exist in `KB/audio_mastering/profiles/`, and say which profiles do.
- `audio_mastering.make_profile` must fail at planning when a profile with that name already exists.

What exists today:
- `interfaces.py`: `Skill` (`name`, `description`, `risk`, `inputs`, `preview(inputs, output_dir)`, `run(ctx, inputs)`), `SkillLookup.settings_for(skill_name)`, `Planner.plan(task, skills, run_id)`, `KnowledgeReader`.
- `planner/claude.py: _read_answer` validates each tool call with `skill.inputs.model_validate`, then calls `preview`. Any error goes into one retry with the errors (`retry_message`); a second invalid answer raises `PlanningError`, and the task waits for the owner with the reason.
- `runner/local.py` validates every step before anything runs (enabled skill, risk, inputs) and fails the run with nothing created on any error.
- The planner already has a read-only `KnowledgeReader` (task 035). The runner's jail knows the read roots (`allowed_inputs` in the core config).

Specs: `../claudechestra-develop/specs/module-contract.md` ("Rules for module authors"), `specs/core.md` (planner, runner), `specs/safety.md`.

## Reasoning

- **An optional method, not a new required one.** `notes` and any future module that doesn't need it stay unchanged. A separate `typing.Protocol` (`CheckedSkill`, `runtime_checkable`) with `check(inputs, ctx) -> None` that raises `ValueError` with a message written for the planner and the owner.
- **One context object** so the signature doesn't grow per need: `CheckContext` with `settings` (the module's validated settings), `kb` (a `KnowledgeReader`, read-only) and `exists(path) -> bool` (true only for an existing path inside the read roots; never raises for a path outside them, it just says no). No reads of file contents, no commands, no writes.
- **Called in both places.** In the planner, after input validation and before `preview`, so the error goes into the existing retry and Claude can fix the step (for example pick the right bounce). In the runner's pre-run validation, so a file deleted or a profile renamed between plan and approval still fails the run before anything is created. The module never repeats the check in `run`.
- **Options considered.** A pydantic validator with validation context: hides the settings in model plumbing and can't reach the KB cleanly. A check inside `preview`: `preview` has no settings and is also used for rendering. Refusing in `run`: what the owner turned down.
- **Release.** Modules depend on core `@main`, so this ships as core **0.1.4** (additive, inside `>=0.1,<0.2`) before audio task 002 merges.

## Implementation

- `interfaces.py`:
  - `CheckContext` Protocol: `settings: BaseModel`, `kb: KnowledgeReader`, `exists(path: str | Path) -> bool`.
  - `CheckedSkill(Skill, Protocol)`, `runtime_checkable`, with `check(self, inputs: BaseModel, ctx: CheckContext) -> None`.
  - Export both from `claudechestra` next to `Skill`.
- A small concrete `StepCheckContext` (dataclass) built from settings, a `KnowledgeReader` and the read roots. `exists` resolves the path like the jail does (`~` expanded, absolute, symlinks resolved) and returns `False` outside the read roots. Reuse the jail's resolution, don't copy it.
- Planner: `Planner.plan` gets what it needs to build the context: the `ClaudePlanner` takes a `SkillLookup`-like `settings_for` and the read roots in its constructor (the KB reader it already has). `_read_answer` calls `check` for a `CheckedSkill` after `model_validate`; a `ValueError` becomes `step N (skill): <message>` in `errors`. Any other exception from `check` becomes `check failed: <type>: <message>`, like `preview`.
- Runner: the pre-run validation calls `check` with the run's settings, the tracked KB (read side) and the jail's read roots; an error fails the run with nothing created, like an invalid input.
- `specs/module-contract.md`: document `check` under the skill rules; `specs/core.md`: planner and runner steps.

### Tests to write first

- A fake checked skill (in the shared test fakes) whose `check` refuses a path not under a folder from its settings and a missing KB note.
- Planner (fake Messages client): a refused step gets one retry whose prompt contains the check message; a fixed second answer gives a plan; a second refusal raises `PlanningError` naming the message.
- Planner: a skill without `check` (`notes.write_note`) plans exactly as before.
- Planner: `check` gets the module's settings, not another module's.
- `StepCheckContext.exists`: true for a file in a read root, false for a missing file, false for a file outside every root (`tmp_path` roots), false for a `..` escape and a symlink out.
- Runner: a step whose `check` refuses fails the run before any step starts, the run log says why, and nothing is written to the output folder.
- `check` raising something other than `ValueError` is reported, not crashing the planner or runner.

## Acceptance criteria

- `CheckedSkill` and `CheckContext` are exported; `notes` is unchanged and its tests pass.
- A refused step is fed back to Claude once, and a still-refused plan fails planning with the skill's message in the task note.
- The runner refuses before anything runs.
- `make check` passes. Specs updated in a companion PR in `claudechestra-develop` (branch `core-043-skill-check`).
- Released as core 0.1.4 (a release task like 042) before `claudechestra-audio-mastering` task 002 merges.

## Out of scope

- A planner tool to list a folder ("master everything in `~/Music/Bounces/EP`"); a later core task.
- Network rules and per-skill system requirements (needed by `audio_mastering.download_track`, its own core task).
- Changing `preview` to see settings.

## Decisions

- `exists` answers for files and folders alike; a skill that needs "is a file" checks the suffix itself (owner, 2026-12-11).

## Open questions

None.
