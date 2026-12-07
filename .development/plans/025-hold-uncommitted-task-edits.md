# Plan 025 — Hold off on task notes with uncommitted owner edits

## Summary

If the owner edits a note in `Agent/Tasks/` on the Mac without committing it (e.g. sets `status: approved`), the next cycle handles it and the agent commits the owner's edit under its own name. **Owner decision:** hold such notes; handle only committed ones.

- **The filter:** `MarkdownTaskStore.poll()` returns an `Agent/Tasks/` note only if `is_committed(rel)`, or if the agent itself touched it this process (`rel in touched_paths()`, the agent's own pending write after a failed commit). `archive()` skips uncommitted notes in the same way.
- **Visibility:** held ids are exposed as `store.held`. The `Poller` emits a new `TASK_HELD` event once when a task becomes held. `TASK_HELD` is a problem (owner decision): `LogNotifier` logs it at WARNING, and monitoring shows it under `/errors`.

## Steps

1. **Bug reproduction first** (`tests/vault/test_task_hold.py`, real git): a committed `planned` note, approved on the Mac without a commit, then one poller cycle with a fake runner. Before the fix the task runs and the agent's commit contains the approval. See it fail.
2. **Store**: unit tests with a predicate lambda (in `test_store.py`), then implement the filter, `held` and the `archive()` skip.
3. **`EventKind.TASK_HELD`** and `notify.py` `_PROBLEMS`: tests in `test_models.py` (kind value `task_held`) and `test_notify.py` (WARNING). Then implement.
4. **Poller**: tests in `test_poller.py`: emitted once across three held cycles, again after release and a second hold. Then implement.
5. The remaining end-to-end tests in `test_task_hold.py`.
6. Specs, `make check`, coverage of changed code (100%).

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/models.py` | `EventKind.TASK_HELD = "task_held"` |
| `src/claudechestra/notify.py` | `TASK_HELD` in `_PROBLEMS` |
| `src/claudechestra/vault/store.py` | `poll()`: `Agent/Tasks/` notes must be committed or agent-touched; held ids in `self._held`; `held` property. `archive()` skips uncommitted, untouched notes. Module and `poll` docstrings updated |
| `src/claudechestra/poller.py` | `Poller` keeps `self._held: set[str]`; after `store.poll()`, emits `TASK_HELD` for new ids and forgets released ones. Message: `"uncommitted changes; waiting for the owner to commit"` |
| `tests/vault/test_store.py` | filter, `held` and archive tests with lambdas |
| `tests/vault/test_task_hold.py` (new) | end-to-end with real git (`vaults` fixture and `test_poller`'s `make_world` style) |
| `tests/test_poller.py` | `TASK_HELD` emission tests |
| `tests/test_models.py`, `tests/test_notify.py` | kind and level |

### Details

- **Inbox to Tasks in the same poll:** the moved note is untracked at its new path, but `_move` adds it to `_touched`, so it is not held. Covered by the existing tests plus one explicit one.
- **Order inside `poll()`:** first the inbox moves (unchanged), then for each note in `Agent/Tasks/`: parse; if actionable and not (committed or touched), add to held and skip. Notes with a non-actionable status (`planned`, `done`) are not checked against git at all, so that check runs only on `new`/`approved`/`running`/`rejected` notes.
  - Edge case: a `planned` note the owner edited (but didn't approve) is not actionable, so it's neither held nor reported. That's correct: the agent doesn't touch it either.
- **`held` holds task ids** (`Agent/Tasks/x.md`) and is reset at the start of each `poll()`.
- **Agent-touched**: `rel in self._touched`, using the store's own record. No new interface.

## Tests first

`tests/vault/test_task_hold.py` (real git: bare remote, mac and phone clones; fake planner and runner as in `test_poller.make_world`; reuse its helpers if importable, otherwise a small local copy):
- `test_uncommitted_approval_on_mac_is_not_run_or_committed`: the bug reproduction. It fails before the fix.
- `test_after_owner_commits_the_approval_it_runs`
- `test_agents_own_uncommitted_write_is_not_held`: an `AgentCommitter` whose first commit fails (the existing "disallowed path" or git-error technique in `test_poller.py`), so the note stays modified and in `touched_paths()`. The next cycle still handles the task.
- `test_phone_approval_is_handled_on_first_cycle`
- `test_uncommitted_finished_note_is_not_archived`: a `done` note 8 days old with an uncommitted owner edit stays in `Agent/Tasks/`.

`tests/vault/test_store.py` (lambda predicates, no git):
- `test_uncommitted_task_note_is_held_and_not_returned`
- `test_held_is_reset_each_poll`
- `test_note_moved_from_inbox_is_not_held` (predicate false for everything except the inbox path)
- `test_agent_touched_note_is_not_held`
- `test_non_actionable_notes_are_not_checked`: a predicate that records the paths it was asked about never sees `planned`/`done` notes.
- `test_archive_skips_uncommitted_untouched_notes`

`tests/test_poller.py`:
- `test_task_held_is_emitted_once_per_hold`: held for three cycles gives one `TASK_HELD`. Released (owner commits) and held again gives a second one.

`tests/test_models.py` / `tests/test_notify.py`: `EventKind("task_held")`; `LogNotifier` logs it at WARNING.

## Spec updates

- `specs/task-lifecycle.md` (Git sync): replace the "Decided … being implemented in core task 025" bullet with the rule (committed or agent-touched), the archive rule, the `task_held` event, and the crash edge case (the agent's own uncommitted write after a crash looks like an owner edit and is held until the owner commits or reverts it).
- `specs/monitoring.md`: `task_held` in the event-kind list and in the problem kinds for `/errors`.
- Re-read right before editing (022 edits `monitoring.md` at the same time).

## Risks and [Guess]es

- Crash edge case (see Spec updates): the safe direction, documented, not engineered around (as the task says).
- [Guess] One `is_committed` call (two git commands) per actionable note per cycle. That's a handful of notes; batch with `git status --porcelain -- Agent/Tasks` only if timings show it.
- Conflict risk with 022: both add to `models.py` (different places).

## Open questions for the reviewer

None.
