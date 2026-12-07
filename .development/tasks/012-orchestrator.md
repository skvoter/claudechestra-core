# 012 — Orchestrator: state machine and plan-hash approval gate

## Context

The heart of core and not replaceable by modules (`../specs/core.md`). Implements the state machine and the plan-hash gate from `../specs/task-lifecycle.md`: it never runs a plan the owner did not see. Depends on 002 (models, protocols); uses fakes for `TaskStore`, `Planner`, `Runner`, `Notifier`, so it can be built before the real planner and runner are done.

## Reasoning

- Pure service with injected collaborators: the most important rules get fast unit tests with in-memory fakes.
- Rendering and hashing the plan live here, because the hash is the gate. One function renders, one normalises and hashes; the same code is used on write and on approve.

## Implementation

### Files

```
src/claudechestra/orchestrator.py
src/claudechestra/plan_render.py
src/claudechestra/notify.py          # LogNotifier, the core default Notifier
tests/test_orchestrator.py
tests/test_plan_render.py
tests/fakes.py                       # add FakeTaskStore, FakePlanner, FakeRunner, FakeNotifier
```

### `plan_render.py`

- `render_plan(plan) -> str`: markdown per step: skill, inputs, outputs, commands, risk; plus summary. Wrapped in the plan markers from task 005.
- `plan_sha(rendered: str) -> str`: SHA-256 of the normalised text (LF endings, trailing whitespace stripped per line, leading/trailing blank lines stripped). Short form (first 16 hex chars) [Guess].

### `Orchestrator(store, planner, runner, notifier, skills_provider, clock, new_run_id, checkpoint)`

`handle(task)` by status:
- `new` → allocate `run_id`, `planner.plan(task, skills)`, write `## Plan`, set `plan_sha`, status `planned`, notify. Planner error → stays `new`, error written under `## Plan` [Guess], event logged.
- `approved` → re-render the current `## Plan` from the note and compare hashes. Mismatch → `planned` with a note "plan changed after approval; review and approve again". Match → status `running`, **call `checkpoint()`** (commit + push so the owner sees `running`), then `runner.run`, write `## Result`, status `done`/`failed`, notify.
- `rejected` → nothing to run; left for archive.
- `running` found at startup (crash mid-run) → `failed` with "interrupted" [Guess]; never re-run automatically.
- Any status change the owner isn't allowed to make (e.g. owner sets `done`) → log and leave the note alone. Track the last status the agent wrote (in memory or from git history) to detect owner-set agent statuses [Guess: compare with the status the agent last committed].

The hash check must use the text **in the note now**, not anything cached.

### Tests to write first

- Full happy path with fakes: `new` → `planned` → (test sets `approved`) → `done`; checkpoint called before the run.
- Edited plan after approval → back to `planned`, runner never called.
- Whitespace-only changes from a phone editor (CRLF, trailing spaces) don't break the hash.
- Runner failure → `failed` with errors in `## Result`.
- Planner failure keeps `new` and doesn't crash.
- `rejected` → runner never called.
- Owner-set `running` is ignored and logged.

## Acceptance criteria

- Plan-hash gate and "never runs an unseen plan" have named tests; runner is never called in any mismatch case.
- `LogNotifier` implemented (log only, the spec default).
- `make check` passes; PR into `develop`.

## Out of scope

- Real planner (014), real runner (010), git and polling loop (015), events for monitoring (Phase 1b).

## Open questions

- What should happen when the planner finds no suitable skill? Recommend: write the explanation under `## Plan`, status `planned` with zero steps; approving an empty plan → `done` with "nothing to do". Confirm with the owner.
