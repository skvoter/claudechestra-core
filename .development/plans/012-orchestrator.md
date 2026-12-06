# Plan 012 — Orchestrator: state machine and plan-hash approval gate

## Summary

Add the orchestrator: a service with injected collaborators that moves a task note through
`new → planned → approved → running → done/failed` and refuses to run any plan the owner did not see.
`plan_render.py` renders a `Plan` to markdown inside the plan markers and hashes the normalised text.
`notify.py` adds `LogNotifier`, the default `Notifier`, which only logs. Unit tests cover every rule
using in-memory fakes. The fake task store is backed by the real `vault.note` functions, so tests can
edit the raw note text, CRLF line endings included.

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-012` on branch
`012-orchestrator`, branched from `origin/develop` (001–006 merged). Tasks 007, 008, 009 and 013 are
in progress in parallel.

## Owner decisions (review of this plan)

- **Q1 approved**: `TaskStore.read_section(task_id: str, section: str) -> str | None` is added to the Protocol here; 007 implements it with this exact signature.
- **Q2 approved**: the plan is embedded as hidden `plan:data` JSON inside the markers.
- **Q3 approved**: after a planner error, no retry until the note's request or feedback changes.
- **Q4 approved**: no suitable skill → zero-step plan, `planned`; approving it → `done` with "Nothing to do".
- **Q5 changed: durable refusal of re-runs.** When a run finishes (`done` or `failed`, including
  "interrupted" and the zero-step "nothing to do"), `## Result` records its run id in a hidden line
  `<!-- run:<run_id> status:<done|failed> -->` (plus a visible `Run: `<run_id>`` line). On `approved`,
  **before** the hash check, the orchestrator reads `## Result` now; if the task's `run_id` is recorded
  there it refuses to run, notifies `invalid_transition` and logs it, and restores the recorded final
  status so it isn't re-logged every poll [Guess]. Because this check runs first, a later hash-mismatch
  note (which replaces `## Result`) can never erase a record for that run id. Tests:
  `test_reapproval_after_done_is_refused`, `test_reapproval_after_failed_is_refused`,
  `test_reapproval_refused_after_restart` (fresh `Orchestrator` on the same store),
  `test_reapproval_after_interrupted_is_refused`.
- All other [Guess] items accepted. Q5 risk below is resolved by this.

## Gaps found while analysing (they shape the design below)

1. **The orchestrator cannot read `## Plan` through `TaskStore`.** The Protocol has `get`/`update`/
   `append_section`, and `Task` does not carry the plan text. The rule says the hash check must use
   the text in the note now. → Add `read_section(task_id, section) -> str | None` to `TaskStore`
   (a one-line delegate to `note.read_section`). This changes the Protocol, so the 007
   `MarkdownTaskStore` (in progress now) must add it too. See open question Q1.
2. **The `Plan` to run must be recovered at approval time.** Planning and approval happen in different
   poll cycles, and maybe in different processes (restart, crash). The task says "re-render the current
   `## Plan` from the note", so the plan has to be readable back from the note itself. → [Guess] the
   rendered block also carries the `Plan` as JSON in a hidden line inside the markers:
   `<!-- plan:data {...} -->`. To prevent `-->` injection, every `--` in the JSON is written as
   `--`. On approval the orchestrator:
   (a) extracts the marker block from the note now,
   (b) parses `plan:data` back into a `Plan`,
   (c) re-renders that `Plan`,
   (d) runs only if `plan_sha(note block) == task.plan_sha == plan_sha(re-rendered)`.
   Because of (c)/(d), the hidden data cannot differ from the visible text the owner approved, and
   editing either one makes it a mismatch. Alternative: keep plans as JSON files in the state dir
   (cleaner note, but they don't survive a move to another machine, and it needs a new store seam).
   See Q2.
3. **The hash covers only the marker block**, from `<!-- plan:start -->` through `<!-- plan:end -->`,
   not the whole `## Plan` section. [Guess] Owner text outside the markers is re-plan feedback and
   never runs, so editing it does not trip the gate. A missing or duplicated marker block counts as
   a mismatch. The spec says "hash of the normalised `## Plan` section", so this needs a small spec
   wording update.
4. **Crash vs owner-set `running`.** 007 returns `running` tasks so that "the orchestrator decides".
   → The orchestrator keeps in memory the last status it wrote for each task (`dict[str, TaskStatus]`).
   If a task shows `running`:
   - Last status written this process is something else → the owner set it: invalid transition, log
     it, leave the note alone.
   - No entry (fresh process), or the agent itself wrote `running` → the run was interrupted: set
     `failed` with "interrupted", and never re-run.
   - [Guess] An owner-set `running` seen only after a restart therefore becomes `failed`. That is safe,
     because nothing runs.
5. **Planner errors under `## Plan` would be read as feedback and retried every poll.** Text outside
   the markers is owner feedback (`note._owner_comment`), and status `new` is polled every 45 s. Each
   retry is a paid Claude call. → [Guess] The error goes inside the plan markers, so it is visible
   but is not feedback, and no `plan_sha` is set. The orchestrator also remembers the failed task's
   fingerprint (sha of title + body + owner_comment + inputs + skill_hint). It does not re-plan until
   the note's request or feedback changes, or the process restarts. See Q3.

## Steps

1. **Fakes** (`tests/fakes.py`): `FakeTaskStore` (dict of note texts; `get` = `parse_note`,
   `update` = `set_fields`, `append_section` = `replace_section`, `read_section`, plus `text(id)` /
   `set_text(id, s)` / `set_status(id, s)` helpers for tests that act as the owner), `FakePlanner`
   (returns a given plan, or raises; records calls), `FakeRunner` (returns a given `RunResult`, or
   raises; records calls), `FakeNotifier` (records events and approval requests). There is a shared
   `calls: list[str]` journal, so a test can assert that the checkpoint ran before the runner.
2. **`TaskStore.read_section`**: test that `FakeTaskStore` satisfies the protocol (protocol-typed
   assignment, as in `tests/test_interfaces.py`), then add the method to `interfaces.py`.
3. **`plan_render`, tests first** (`tests/test_plan_render.py`), then the implementation.
4. **`LogNotifier`, tests first** (`caplog`), then the implementation.
5. **Orchestrator, tests first** (`tests/test_orchestrator.py`), one status at a time: `new`, then
   `approved` (gate), then `running`/invalid transitions, then `rejected`.
6. Spec update, `make check`, coverage, small commits. Push and open the PR only after the
   implementation is approved.

## Files touched

New:
- `src/claudechestra/plan_render.py`
  - `render_plan(plan: Plan) -> str`: a markdown block wrapped in `PLAN_START`/`PLAN_END` (imported
    from `vault.note`, one source). Contents: the summary, then per step `### Step n: <skill>` with
    **Risk**, **Inputs** (each `key`: JSON value, in insertion order), **Outputs** (bulleted paths),
    **Commands** (a fenced code block whose fence is longer than any backtick run in the commands),
    then the `<!-- plan:data … -->` line. A plan with zero steps renders "No steps: nothing will run."
    Deterministic: the same `Plan` always gives the same text.
  - Escaping: summary lines that start with `#` get a `\` prefix (`replace_section` rejects level-1/2
    headings, and they would break the section structure). Inline values go in code spans sized
    against their backticks. Any `<!--` / `-->` in planner text is neutralised, so the markers can't
    be forged.
  - `extract_plan_block(section: str | None) -> str | None`: the single marker block, or `None` if it
    is missing or appears more than once.
  - `parse_plan_block(block: str) -> Plan | None`: reads `plan:data` back into a `Plan`; returns
    `None` if it is absent or invalid.
  - `normalise(text) -> str` and `plan_sha(rendered: str) -> str`: CRLF/CR → LF, trailing whitespace
    stripped per line, leading and trailing blank lines stripped. The hash is SHA-256, first 16 hex
    characters [Guess, from the task].
- `src/claudechestra/notify.py`: `LogNotifier(logger: logging.Logger | None = None)`:
  `notify(event)` logs `kind task_id run_id message` (WARNING for error kinds: `run_failed`,
  `planner_error`, `plan_hash_mismatch`, `invalid_transition`; INFO otherwise), and
  `ask_approval(task, plan)` logs at INFO with the task id, title, step count and plan sha.
- `src/claudechestra/orchestrator.py`: `class Orchestrator`
  - `__init__(store: TaskStore, planner: Planner, runner: Runner, notifier: Notifier,
    skills_provider: Callable[[], Sequence[Skill]], clock: Callable[[], datetime],
    new_run_id: Callable[[], str], checkpoint: Callable[[], None], output_root: Path)`.
    `output_root` is added to the task's list, because `RunContext.output_dir` = `output_root / run_id`.
  - `handle(task: Task) -> None`. It re-reads the note with `store.get(task.id)`, so it never acts on
    a stale snapshot, then dispatches on status:
    - `new`: if the planning fingerprint is unchanged since a failure, skip. Otherwise
      `run_id = new_run_id()` and `plan = planner.plan(task, skills_provider(), run_id)`. A
      `plan.run_id` that differs from `run_id` counts as a planner error. Then `rendered =
      render_plan(plan)`, `append_section(id, "Plan", rendered)`, `update(status=planned,
      run_id=run_id, plan_sha=plan_sha(rendered))`, notify `task_planned`, and `ask_approval`.
      If the planner raises: write the error block, stay `new`, notify `planner_error`, and remember
      the fingerprint.
    - `approved`: extract the block from `store.read_section(id, "Plan")` now, then parse it,
      re-render it and compare the three hashes (gap 2). On any mismatch, or a missing `plan_sha`,
      `run_id` or block, or unparseable data: set `planned`; replace `## Result` with "Plan changed
      after approval; review and approve again."; notify `plan_hash_mismatch`; the runner is never
      called. On a match: set `running`, call `checkpoint()`, notify `run_started`, then
      `runner.run(plan, RunContext(run_id, task_id, output_root / run_id))`. Write `## Result`
      (outputs, errors, link `[[<log_path>]]`) and set `done`/`failed`, then notify `run_done`/
      `run_failed`. If the runner raises: `failed` with the exception text in `## Result`. If
      `checkpoint()` raises: log it and still run [Guess].
    - Empty plan, approved: `done` with "Nothing to do"; the runner is not called (see Q4).
    - `running`: see gap 4.
    - `rejected`: no-op. Archiving is in 007.
    - `planned`/`done`/`failed`: no-op. If the in-memory last-written status for this task differs,
      notify `invalid_transition` (owner set an agent-only status) and leave the note alone.
  - Private `_set(task_id, **fields)` writes through the store and records the status in
    `_last_written`.
- `tests/test_plan_render.py`, `tests/test_orchestrator.py`, `tests/test_notify.py`

Changed:
- `src/claudechestra/interfaces.py`: `TaskStore.read_section`.
- `tests/fakes.py`: the fakes above.
- `specs/task-lifecycle.md`: the hash covers the marker block (gap 3); the `plan:data` line (gap 2);
  `running` handling (gap 4); planner-error handling (gap 5).
- `specs/core.md`: `TaskStore.read_section` in the abridged interface listing.

No new dependencies.

## Tests first

`tests/test_plan_render.py`:
- The render contains the summary and, per step, skill, inputs, outputs, commands and risk, inside
  the markers.
- The render is deterministic, and `parse_plan_block(extract_plan_block(render(p))) == p` (round trip).
- `plan_sha` is unchanged by CRLF, trailing spaces/tabs and leading/trailing blank lines; it changes
  when a command, input value or risk changes.
- The hash is 16 lowercase hex characters.
- Escaping: a summary with `## Result`, a command containing ``` and `-->` in an input value. The
  block still parses back to the same plan, and `replace_section` accepts it.
- `extract_plan_block`: none / one / two blocks.
- A zero-step plan renders "nothing will run".

`tests/test_notify.py`: `LogNotifier` logs events at the right level and logs approval requests
(`caplog`).

`tests/test_orchestrator.py` (all fakes; no mocks):
- `test_happy_path_new_to_done`: `new → planned` (plan section written, `plan_sha` and `run_id` set,
  `ask_approval` called) → the test sets `approved` in the note text → `done`, `## Result` written.
  The journal shows `checkpoint` before `runner.run`, and the status was `running` when the
  checkpoint ran.
- `test_gate_edited_plan_after_approval_never_runs`: a command line is edited in the note →
  `planned`, the Result note says why, `plan_hash_mismatch` is notified, the runner is not called.
- `test_gate_edited_hidden_plan_data_never_runs`: the `plan:data` JSON is changed but the visible
  text is not → mismatch, runner not called.
- `test_gate_plan_sha_field_edited_never_runs`, `test_gate_missing_plan_block_never_runs`,
  `test_gate_duplicated_plan_block_never_runs`, `test_gate_approved_without_plan_never_runs`.
- `test_gate_uses_note_text_now`: the note is edited between `poll` (stale `Task` object) and
  `handle` → mismatch.
- `test_gate_tolerates_phone_whitespace`: CRLF throughout plus trailing spaces → runs.
- `test_owner_feedback_outside_markers_does_not_trip_gate`.
- `test_runner_failure_sets_failed_with_errors`, `test_runner_exception_sets_failed`.
- `test_planner_failure_keeps_new_and_does_not_crash`: the error is inside the markers, not read as
  `owner_comment`, and there is no `plan_sha`. A second `handle` of the unchanged note does not call
  the planner again; after the owner adds feedback it does.
- `test_planner_wrong_run_id_is_planner_error`.
- `test_replan_allocates_new_run_id`.
- `test_rejected_never_runs`.
- `test_owner_set_running_is_ignored_and_logged` (same orchestrator instance planned it, so
  last-written is `planned`): note untouched, `invalid_transition` notified, runner not called.
- `test_running_at_startup_is_marked_interrupted` (fresh orchestrator): `failed`, "interrupted",
  runner not called.
- `test_owner_set_done_is_logged_and_left_alone`.
- `test_empty_plan_approved_is_done_nothing_to_do` (pending Q4).
- `test_checkpoint_failure_still_runs` (pending the [Guess]).

No markers are needed: everything is offline and in memory.

## Risks and [Guess]es

- [Guess] The hash covers only the marker block, not the whole `## Plan` section (gap 3).
- [Guess] The plan is embedded as hidden `plan:data` JSON in the note (gap 2).
- [Guess] The short hash is 16 hex characters (from the task).
- [Guess] Crash detection is in memory: an owner-set `running` seen only after a restart becomes
  `failed` (gap 4). Detecting owner-set statuses is also in memory only (no git history).
- [Guess] Planner errors go inside the markers, and re-planning is suppressed until the note changes
  (gap 5).
- [Guess] On a hash mismatch, the reason is written to `## Result`, which the agent owns. Writing it
  outside the markers in `## Plan` would turn it into feedback.
- [Guess] If `checkpoint()` fails, the run still goes ahead. The owner just doesn't see `running`
  yet.
- [Guess] `append_section` replaces the section body (as `note.replace_section` does). On re-plan,
  the owner's old feedback is dropped from the note (it stays in git history).
- Risk: phone editors that reformat markdown (list markers, smart quotes) cause a mismatch → back to
  `planned`. That is the safe direction, but it could be annoying. Only whitespace and line endings
  are normalised.
- Re-running a finished task is refused durably via the run record in `## Result` (Q5 decision).
  [Guess] the refusal restores the recorded final status.
- Risk: the Protocol change (`read_section`) collides with 007 in parallel. The fix is trivial, but
  whichever PR merges second must reconcile it.
- Events go through `Notifier.notify` plus `logging`. No `EventSink` yet (Phase 1b).

## Open questions for the owner

- **Q1**: Add `TaskStore.read_section(task_id, section)` to the Protocol (recommended), and ask 007
  to implement it? The alternative is adding `plan_text` to `Task`.
- **Q2**: Recover the plan to run from hidden `plan:data` JSON in the note (recommended: survives
  restarts and is verified against the visible text), or from JSON files in the state dir?
- **Q3**: After a planner error, suppress retries until the note changes (recommended), retry every
  poll, or use time-based backoff?
- **Q4** (from the task): the planner finds no suitable skill → explanation plus zero steps,
  `planned`; approving it → `done` "nothing to do". Confirm?
- **Q5**: Should approving a task that already has a run (`## Result` filled for this `run_id`) be
  refused durably, or is the in-memory last-written check enough for MVP?
