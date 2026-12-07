# 015 — Poll cycle and kill switch

## Context

Phase 1 Poller (`../specs/core.md`, `../specs/task-lifecycle.md` Git sync, `../specs/safety.md` Kill switch). Ties together git sync (006), task store (007), orchestrator (012) and archive. One cycle: pull → stop if paused → poll tasks → handle each → archive → commit touched paths → push.

## Reasoning

- Make one cycle a plain function/method (`run_cycle()`) that tests drive step by step against real temp git repos; the endless loop with sleep is a thin wrapper (task 017).
- The orchestrator's `checkpoint` (commit + push before a run) is provided here, since this is where git and the store meet.

## Implementation

### Files

```
src/claudechestra/poller.py
tests/test_poller.py
```

### `Poller(sync, store, orchestrator, vault, log)`

`run_cycle() -> CycleReport`:
1. `sync.pull()`. On failure: write a short note to `Agent/Logs/sync-<date>.md` [Guess], skip to step 6 (still try to push pending local commits next time).
2. If `Agent/STOP.md` exists: report `paused`, do nothing else.
3. `store.poll()`; for each task, `orchestrator.handle(task)`; exceptions from one task are logged and don't stop the others.
4. `store.archive(now)`.
5. `sync.commit(store.touched_paths() + log paths, message)` with a message like `agent: plan task-x; done task-y`.
6. `sync.push()`; failure is fine, retried next cycle.

`checkpoint()`: commit current touched paths + push, used by the orchestrator before a run.

### Tests to write first (real temp repos: bare remote + "mac" and "phone" clones)

- New note pushed from phone → after one cycle, phone pulls and sees it moved to `Tasks/` with a plan and `status: planned` (fake planner).
- `STOP.md` present → no task processed, nothing committed.
- Pull conflict → no crash; next cycle after the conflict is resolved processes normally.
- One task whose handling raises doesn't block another.
- Agent commits contain only `Agent/` paths and author `agent`.
- `running` is pushed before the run starts (checkpoint), observable from the phone clone mid-run via a fake runner that pulls in the phone clone.

## Acceptance criteria

- Kill switch has a named test. `make check` passes; PR into `develop`.

## Out of scope

- Sleep loop, signals, launchd (task 017). Events/status file for monitoring (Phase 1b).

## Open questions

- Kill switch via a file means it takes effect only after the owner pushes it, and not during a running run (see task 010). Fine for MVP?
