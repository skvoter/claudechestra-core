# 025 — Hold off on task notes with uncommitted owner edits

## Context

Follow-up to task 019. Spec `../claudechestra-develop/specs/task-lifecycle.md` (Git sync) says the agent never commits the owner's uncommitted edits. Task 019 enforced this for the Inbox only: an inbox note is picked up only once committed (`MarkdownTaskStore(is_committed=VaultSync.is_committed)`).

Still open, listed as `[Open]` in task-lifecycle.md: notes already in `Agent/Tasks/`. Example: on the Mac the owner sets `status: approved` (or edits the request of a `new`/`rejected` task) and does not commit. The next cycle's `store.poll()` returns the task, the orchestrator handles it and writes the note (`running`, `## Result`), and `VaultSync.commit` stages the whole file. The owner's edit is now committed under author `agent`. The approval also runs before it is on the remote, so the phone and git history never show who approved.

**Owner decision (2026-12-07): hold off. Take only committed notes.** A task note in `Agent/Tasks/` with uncommitted changes is not handled until it is committed. Obsidian Git on the desktop auto-commits, so in practice this is a short delay.

## Reasoning

- **Filter in the store, as in 019.** `poll()` already decides what is actionable; it gains "and committed" for `Agent/Tasks/` notes, using the same injected `is_committed`. The orchestrator stays git-unaware.
- **The agent's own uncommitted writes must not block it.** Within a process the agent writes a note and commits it at the end of the cycle, or at the checkpoint before a run. If that commit fails (the paths are kept for the next cycle, task 015), the note is "uncommitted" through no fault of the owner. A note in the store's own `touched_paths()` is the agent's pending change, so it is not held. This is a known edit, not the owner's.
  - Edge case: the agent writes, the commit fails, the agent crashes. The touched list is lost, the note looks like an owner edit and is held. That is the safe direction (nothing runs). It shows up in monitoring as a held task, and the owner commits or reverts it. Document this; don't build crash recovery for it.
- **`archive()` leaves uncommitted notes alone too**: moving a note commits its content.
- **Visibility**: a held task should not be a silent mystery. Add `EventKind.TASK_HELD` ("waiting for the owner to commit") and emit it **once per held state**: when a task becomes held, not every cycle. The store has no notifier, so `poll()` exposes the held ids (`held` property, like `skipped`). The `Poller` emits the event when a task id enters the held set, and nothing while it stays there. Monitoring shows held tasks under `/errors` and in the pending list.
- **Cost**: one `is_committed` call (two git commands) per note in `Agent/Tasks/` per cycle. Notes are archived after 7 days, so this is a handful. If timings show it, batch with one `git status --porcelain -- Agent/Tasks` per cycle. Not now.

## Implementation

### Files

```
src/claudechestra/models.py          # EventKind.TASK_HELD
src/claudechestra/vault/store.py     # poll()/archive() skip uncommitted, not-agent-touched notes; held
src/claudechestra/poller.py          # emit TASK_HELD on entering the held set
src/claudechestra/notify.py          # TASK_HELD logged at WARNING? (see open question)
tests/vault/test_store.py
tests/vault/test_inbox_pickup.py     # or a new tests/vault/test_task_hold.py with real git
tests/test_poller.py
```

### Store

- `poll()`: after moving committed inbox notes, a note in `Agent/Tasks/` is returned only if it is actionable **and** (`is_committed(rel)` **or** `rel in self._touched`). Held notes go into `self._held` (a list, reset at the start of each `poll`).
- `archive()`: skip a finished note that is not committed and not agent-touched.
- `held -> list[str]`: task ids held by the last `poll`.

### Poller

- After `store.poll()`, compare `store.held` with the previous cycle's set. Emit `TASK_HELD` (task id, message "uncommitted changes; waiting for the owner to commit") for each new id. Forget ids that are no longer held.

### Tests to write first

Real temp repos (the `vaults` fixture: bare remote, "mac" and "phone" clones):
- **Reproduces the bug** (fails before the fix): a `planned` task is committed and pushed; on the Mac clone the owner sets `status: approved` without committing; one cycle with a fake runner. Before the fix the task runs and the agent's commit contains the approval. After the fix nothing runs, the note is unchanged, and no agent commit touches it.
- After the owner commits the approval, the next cycle runs it.
- The agent's own pending write is not held: a fake committer that fails once leaves the note uncommitted and in `touched_paths()`; the next cycle still handles it.
- An approval pushed from the phone and pulled is handled on the first cycle (committed, so not held).
- `archive()` leaves an uncommitted, 8-day-old `done` note in `Agent/Tasks/`.
- `TASK_HELD` is emitted once while the note stays held for three cycles, and again if it is held a second time after being released.

## Acceptance criteria

- The agent never handles, moves or commits a task note with uncommitted owner edits (bug-reproduction test).
- The agent's own uncommitted writes do not stall a task.
- A held task is visible as one `task_held` event.
- `make check` passes; coverage of changed code 100%.
- `../claudechestra-develop/specs/task-lifecycle.md` (Git sync) updated in the same PR: replace the `[Open]` bullet with the rule, the touched-paths exception and the crash edge case. `monitoring.md`: add `task_held` to the event kinds and the `/errors` list.
- PR into `develop`.

## Out of scope

- Crash recovery for the agent's own uncommitted writes (see Reasoning).
- Auto-committing owner edits for them.

## Open questions

- Should `task_held` count as a problem (WARNING in `LogNotifier`, shown under `/errors`) or as information? Recommend a problem. The task is blocked until the owner acts, and a Telegram notifier would want to tell them.
