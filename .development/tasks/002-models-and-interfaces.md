# 002 — Domain models and core interfaces

## Context

Phase 0 of the roadmap (`../specs/roadmap.md`): "Write `interfaces.py`, `models.py` and the manifest schema. No behaviour yet." Task 001 set up tooling; this task adds the typed vocabulary every later task builds on. The manifest schema is split out into task 003 to keep this PR focused.

Read first: `../CLAUDE.md`, `../specs/core.md` (Interfaces, Models), `../specs/task-lifecycle.md` (statuses, note fields, ids), `../specs/safety.md` (risk levels), `../specs/monitoring.md` (Event, used from Phase 1b).

## Reasoning

- Every Phase 1 component depends on these types. Fixing them first lets later tasks be built and tested independently against fakes.
- The spec says "exact signatures are for the implementer to finalise in Phase 0; keep them minimal and typed", and expects a revision in Phase 3. So aim for minimal, not complete.
- `pydantic` for models (validation of planner output and note frontmatter); `typing.Protocol` for interfaces so tests use plain fakes.

Decisions to take in this task (flag as `[Guess]` in the PR):
- **`TaskStore.update` signature.** The spec sketch uses `**fields`, which strict mypy can't check. Use explicit keyword-only optional args (`status`, `run_id`, `plan_sha`) or a small `TaskUpdate` model. Pick one.
- **Skill preview.** The rendered plan must list "outputs and commands it will run" per step (task-lifecycle.md), which the planner can't know. Add `Skill.preview(inputs, output_dir) -> StepPreview` (expected outputs, commands) to the `Skill` protocol. This changes `core.md`: update it in this PR.
- **When `run_id` is assigned.** Preview outputs live under `~/AgentOutput/<run_id>/`, and they're part of the hashed plan text, so `run_id` must exist at planning time. Proposed: the orchestrator allocates `run_id` when it writes the plan (a re-plan gets a new one). Document this in `task-lifecycle.md`.

## Implementation

### Files

```
src/claudechestra/models.py
src/claudechestra/interfaces.py
src/claudechestra/ids.py          # run_id generation
tests/test_models.py
tests/test_ids.py
```

Add `pydantic` as a runtime dependency.

### Models (`models.py`)

- `TaskStatus` (`StrEnum`): `new, planned, approved, running, done, failed, rejected`.
- `Risk = Literal["read", "write", "destructive"]`.
- `Task`: `id` (vault-relative note path), `title`, `body` (request text), `status`, `created`, `skill_hint: str | None`, `inputs: list[str]`, `run_id: str | None`, `plan_sha: str | None`, `owner_comment: str | None` (feedback found under `## Plan` on re-plan).
- `StepPreview`: `outputs: list[str]`, `commands: list[str]`.
- `Step`: `skill` (name), `inputs: dict[str, Any]` (validated against the skill schema elsewhere), `outputs`, `commands`, `risk`.
- `Plan`: `steps`, `summary`, `run_id`. Rendering to markdown is task 012, not a model method.
- `RunResult`: `status` (`done`/`failed`), `outputs: list[str]`, `errors: list[str]`, `log_path`.
- `SkillResult`: `outputs: list[str]`, `message: str`.
- `NoteRef`: `path`, `title`.
- `Event`: `ts`, `kind` (`StrEnum`, kinds from `monitoring.md`), `task_id`, `run_id`, `message`.
- All models frozen where practical.

### Interfaces (`interfaces.py`)

`TaskSource`, `TaskStore`, `Planner`, `Runner`, `KnowledgeBase`, `Notifier`, `Skill` as in `core.md`, with the changes above. Plus the context types skills and runners receive:
- `RunContext`: `run_id`, `task_id`, `output_dir`.
- `SkillContext` protocol: `settings` (module settings model), `files` (path-jailed file API, protocol only here; implemented in task 009), `kb: KnowledgeBase`, `log` (a `logging.Logger`), `commands` (command helper protocol, implemented in task 011). It must not expose the vault path, secrets or a shell.

### `ids.py`

`new_run_id(now: datetime, rand: Callable[[], str]) -> str` producing `20261205-2110-a3f9`. Inject the clock and the randomness; no mocking.

### Tests to write first

- Models validate good data and reject bad (unknown status, bad risk, missing title).
- `TaskStatus` round-trips from frontmatter strings.
- `new_run_id` format with a fixed clock and a fixed suffix; two calls with different suffixes differ.
- A minimal class written in the test that satisfies `Skill` and `Planner` type-checks (mypy covers this; the test just instantiates it).

## Acceptance criteria

- Models and protocols exist, are fully typed and documented with one-line docstrings.
- `core.md` and `task-lifecycle.md` updated for `Skill.preview`, the `update` signature and `run_id` timing.
- No behaviour beyond validation and `new_run_id`.
- `make check` passes; PR into `develop` lists the `[Guess]` items.

## Out of scope

- Manifest model (task 003). Plan rendering and hashing (task 012). Any I/O.

## Open questions

- None blocking. If the owner disagrees with assigning `run_id` at planning time, the fallback is a `<run_id>` placeholder in previews.
