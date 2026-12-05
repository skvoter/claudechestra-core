# 007 — Markdown-folder TaskSource and TaskStore

## Context

Phase 1 default storage: task notes in `Agent/Inbox/` and `Agent/Tasks/` of the vault clone. Implements the `TaskSource` and `TaskStore` protocols (task 002) using the note functions (task 005). Also covers "archive finished tasks after 7 days". See `../specs/task-lifecycle.md` (Vault, State machine, Ids).

## Reasoning

- One adapter class for the folder; all text logic stays in `vault/note.py`.
- The store reports which files it touched, so the poller can commit exactly those paths (task 006 refuses anything else).

## Implementation

### Files

```
src/claudechestra/vault/store.py
tests/vault/test_store.py
```

### `MarkdownTaskStore(vault: Path, clock: Callable[[], datetime])`

- `poll() -> list[Task]` (TaskSource):
  - Moves every `Agent/Inbox/*.md` with `status: new` to `Agent/Tasks/` (same file name; on name clash add a numeric suffix). Never overwrites.
  - Returns tasks in `Agent/Tasks/` whose status needs agent action: `new`, `approved`, `rejected` (to archive), plus `running` (to detect runs interrupted by a crash; the orchestrator decides).
  - Unparseable notes are skipped and reported (returned separately or logged), never crash the poll.
- `get(task_id)`, `update(task_id, ...)`, `append_section(task_id, section, text)` (TaskStore), using `note.py`. Writes are atomic (temp file + rename).
- `archive(now) -> list[str]`: moves `done`/`failed`/`rejected` notes older than 7 days (by last status change; use file mtime [Guess] or an `updated` field) to `Agent/Archive/`.
- `touched_paths() -> list[str]` and `reset_touched()`: vault-relative paths changed since the last commit, including moves (old and new path).
- Only ever reads/writes under `Agent/`. Path traversal in task ids (`../`) raises.

### Tests to write first

- Inbox note with `status: new` is moved and returned; an inbox note with another status is left alone.
- Name clash in `Tasks/` gets a suffix, nothing overwritten.
- `update` + `get` round trip; owner text preserved (relies on task 005).
- Archive moves only old finished tasks; uses the injected clock.
- `touched_paths` lists both sides of a move.
- A corrupt note doesn't stop other tasks being returned.

## Acceptance criteria

- Implements `TaskSource` and `TaskStore` (mypy-checked by assigning to protocol-typed variables in a test).
- `make check` passes; PR into `develop`.

## Out of scope

- Git (task 006), state transitions (task 012).

## Open questions

- "Older than 7 days" from what? Proposal: last modification of the note by the agent (file mtime is lost on git clone; prefer an `updated` frontmatter field the agent writes) [Guess]. If adopted, add `updated` to the agent-owned fields in `task-lifecycle.md`.
