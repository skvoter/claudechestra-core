# 023 — Read-only task reader for monitoring

## Context

`claudechestra-monitoring` lists tasks by status (`GET /tasks?status=`), groups the ones waiting (`GET /tasks/pending`) and shows one task with its plan and result (`GET /tasks/{task_id}`). Spec: `../claudechestra-develop/specs/monitoring.md`. The spec says monitoring reads the vault **through core's parser** so note parsing has one source, and it never writes to the vault or runs git.

Core today cannot serve that:
- `TaskStore` (interfaces.py) has `get`, `update`, `append_section`, `read_section`, and no listing.
- `MarkdownTaskStore.poll()` lists tasks but also **moves** inbox notes. `get`/`read_section` only accept `Agent/Tasks/<name>.md`, so archived notes cannot be read. The constructor needs `is_committed`, which monitoring has no business providing.

## Reasoning

- **A separate read-only class, `MarkdownTaskReader(vault)`**, not new methods on the store. It cannot write by construction (no write methods, no git, no touched paths), so monitoring can import it without any risk of changing the vault. The store keeps its own focused job.
- **No new `Protocol`**: there is one implementation, and tests use real temp vaults (CLAUDE.md: add an abstraction only with a second implementation or a test seam). Monitoring depends on the concrete class.
- **Reuse, don't duplicate**: the folder constants (`INBOX`, `TASKS`, `ARCHIVE`), note listing and parsing already live in `vault/store.py` and `vault/note.py`. Move the shared read helpers (list `*.md` in a folder, parse with skip-on-error) to module-level functions both classes use, instead of copying them.
- **What a listing returns**: monitoring needs the folder (inbox, tasks or archive) and when the note last changed (`updated` in the spec). `Task` has neither, and adding them to `Task` would leak storage details into the domain model. Add `TaskEntry(task: Task, folder: Literal["inbox", "tasks", "archive"], updated: datetime)` to `models.py`, where `updated` is the file's mtime as an aware datetime.
- **Ids for archived and inbox notes** are their vault paths (`Agent/Archive/x.md`, `Agent/Inbox/x.md`), consistent with "task id = note path".
- **Unreadable notes** are skipped and reported (like `MarkdownTaskStore.skipped`), so monitoring can show "2 notes could not be read" instead of failing the request.
- **Path safety**: `read(task_id)` accepts only `Agent/{Inbox,Tasks,Archive}/<name>.md`, directly in the folder, with the same resolve checks as `_task_path` (no `..`, no symlink escape). Monitoring passes user-supplied ids from URLs, so this matters. Generalise `_task_path` into one checked function with the allowed folders as a parameter, rather than writing a second checker.

## Implementation

### Files

```
src/claudechestra/models.py          # TaskEntry
src/claudechestra/vault/store.py     # shared helpers; MarkdownTaskReader; _task_path generalised
tests/vault/test_reader.py
tests/vault/test_store.py            # unchanged behaviour; adjust only if helpers moved
```

### `MarkdownTaskReader(vault: Path, tz: tzinfo | None = None)`

- `list(statuses: Collection[TaskStatus] | None = None, *, folders=("inbox", "tasks", "archive")) -> list[TaskEntry]`: every parseable note in those folders whose status is in `statuses` (all if `None`), newest `updated` first.
- `read(task_id) -> TaskEntry`: one note from any of the three folders; `TaskIdError` for a bad id, `FileNotFoundError` if missing.
- `read_section(task_id, section) -> str | None`: `## Plan` / `## Result`, same rules as the store's.
- `skipped -> list[SkippedNote]`: notes the last `list` could not parse.

### Tests to write first

`tests/vault/test_reader.py` with notes written into a `tmp_path` vault (no git needed):
- Lists notes from all three folders with the right `folder`, and filters by one or several statuses.
- Ordering by `updated` (set mtimes with `os.utime`).
- `read` works for an archived note and an inbox note; `read_section` returns the plan of an archived note.
- Bad ids are refused: `Agent/Tasks/../x.md`, `/etc/passwd`, `Agent/Other/x.md`, `Agent/Tasks/sub/x.md`, a symlink in `Agent/Tasks/` pointing outside the vault.
- A broken note is skipped, listed in `skipped`, and does not fail `list`.
- **Read-only**: after `list`, `read` and `read_section` over a vault with a `new` inbox note, the vault's files and mtimes are unchanged (compare a snapshot of paths, contents and mtimes).
- The class has no write methods (no `update`, `append_section`, `poll`, `archive`): a simple `hasattr` test documents the intent.

## Acceptance criteria

- Monitoring can list, filter and read tasks in all three folders without being able to change anything.
- Existing store tests pass unchanged (behaviour of `MarkdownTaskStore` is the same).
- `make check` passes; coverage of the new code 100%.
- `../claudechestra-develop/specs/monitoring.md` updated in the same PR: monitoring reads the vault through `MarkdownTaskReader`, not `TaskStore`.
- PR into `develop`.

## Out of scope

- Parsing run logs (`Agent/Logs/<run_id>.md`). Monitoring serves them as raw markdown for v1.
- Caching. Monitoring may re-read on every request; the vault is small.

## Open questions

None.
