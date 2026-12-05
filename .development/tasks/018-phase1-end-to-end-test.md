# 018 — Phase 1 end-to-end lifecycle test

## Context

Phase 1 "done when" (`../specs/roadmap.md`, `../specs/core.md` Testing expectations): a task note in a test vault goes `new → planned → approved → running → done` end to end with a fake module, planner may be stubbed. Until `claudechestra-testing` exists (Phase 2), this test lives in core (`../specs/testing.md`).

## Reasoning

- Earlier tasks test pieces; this one proves the wiring through the real composition root, real git and the real runner child process, with only the planner stubbed.
- It also becomes the regression test for every later change to core.

## Implementation

### Files

```
tests/e2e/test_lifecycle.py
tests/e2e/conftest.py      # bare remote, "mac" vault clone, "phone" clone, config in tmp_path
tests/fake_module/         # reuse from task 013; skill writes a small file to output_dir
```

### Scenarios (each drives `claudechestra run --once` or `Daemon.run_cycle()` via `build_daemon` with a recorded/fake planner)

1. **Happy path:** phone pushes `Agent/Inbox/t.md` (`status: new`) → cycle → phone pulls: note in `Tasks/`, `## Plan` written, `status: planned`, `plan_sha` set → phone sets `approved`, pushes → cycle → phone pulls: `status: done`, `## Result` lists the output file, which exists under the output root; `Agent/Logs/<run_id>.md` exists and lists the command.
2. **Edited plan:** phone edits the plan and approves → cycle → `planned` again, no output created.
3. **Rejected:** phone sets `rejected` → no run; after the clock moves 8 days, note is in `Agent/Archive/`.
4. **Kill switch:** phone pushes `Agent/STOP.md` → new task not picked up; remove it → picked up.
5. **Destructive skill:** fake module has a `destructive` skill; a plan using it fails pre-flight with nothing written.
6. **Agent commits** across all scenarios touch only `Agent/` and are authored by `agent`; no force-push in the remote's reflog.

## Acceptance criteria

- All scenarios pass in `make test` (no network; git required, skip if missing).
- Roadmap Phase 1 "done when" satisfied; update `../specs/roadmap.md` status and the Obsidian core roadmap checklist.
- `make check` passes; PR into `develop`.

## Out of scope

- Real Claude API (covered by the opt-in `llm` test in task 014). Real modules (Phase 2, `claudechestra-testing`).
