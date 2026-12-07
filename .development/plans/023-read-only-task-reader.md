# Plan 023 — Read-only task reader for monitoring

## Summary

Monitoring needs to list and read task notes in `Agent/Inbox/`, `Agent/Tasks/` and `Agent/Archive/` through the core's parser, without being able to change anything. The new `MarkdownTaskReader(vault)` in `vault/store.py` has only `list`, `read`, `read_section` and `skipped`: no writes, no git, no touched paths. Listing returns a new `TaskEntry(task, folder, updated)` model. The folder listing, tolerant parsing and the task-id check are shared with `MarkdownTaskStore` (moved to module-level functions), not copied. The store's behaviour is unchanged.

## Steps

1. **`TaskEntry` model**: test in `tests/test_models.py` (frozen, `folder` limited to the three literals), then add it to `models.py`.
2. **Shared test helpers**: move `note_text`, `put`, `age` from `tests/vault/test_store.py` into `tests/vault/notes.py`; `test_store.py` imports them. A pure move, run the store tests (green).
3. **Generalised id check**: tests for `checked_note_path(vault, task_id, folders)` (valid ids in each folder, all refused shapes), then extract it from `MarkdownTaskStore._task_path`. The store calls it with `(TASKS,)`, so the existing store id tests must stay green.
4. **Shared read helpers**: `list_notes(vault, folder)` and `parse_or_skip(vault, rel, skipped)` move out of the class as module functions; the store uses them. Store tests stay green.
5. **`MarkdownTaskReader`**: tests (below) fail on import, then implement.
6. Specs, `make check`, coverage.

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/models.py` | `TaskFolder = Literal["inbox", "tasks", "archive"]`; `TaskEntry(_Model)`: `task: Task`, `folder: TaskFolder`, `updated: datetime` |
| `src/claudechestra/vault/store.py` | module functions `checked_note_path`, `_list_notes`, `_parse_or_skip`; `MarkdownTaskStore` uses them (no behaviour change); new `MarkdownTaskReader` |
| `tests/vault/notes.py` (new) | shared note fixtures (moved) |
| `tests/vault/test_store.py` | imports the moved helpers |
| `tests/vault/test_reader.py` (new) | reader tests |
| `tests/test_models.py` | `TaskEntry` test |

### `MarkdownTaskReader(vault: Path)`

- `FOLDERS: dict[TaskFolder, str] = {"inbox": INBOX, "tasks": TASKS, "archive": ARCHIVE}`.
- `list(statuses: Collection[TaskStatus] | None = None, *, folders: Collection[TaskFolder] = ("inbox", "tasks", "archive")) -> list[TaskEntry]`: sorted by `updated` descending, then by id for a stable order.
- `read(task_id: str) -> TaskEntry`: `TaskIdError` for an id outside the three folders, `FileNotFoundError` if missing, `NoteFormatError` if unparseable.
- `read_section(task_id, section) -> str | None`.
- `skipped -> list[SkippedNote]`: from the last `list`.
- `updated`: `datetime.fromtimestamp(stat.st_mtime).astimezone()` (an aware local time, matching core's clock style). [Guess] No injected tz: the task's `tz` parameter is dropped as YAGNI, since there's one machine and one zone. Easy to add.

### `checked_note_path(vault, task_id, folders) -> Path`

The current `_task_path` rules, with `folder in folders` instead of `== TASKS`: the name ends `.md`, doesn't start with `.`, has no `\`, isn't `.`/`..`, and `path.resolve().parent == vault.resolve() / folder` (catches `..` and symlink escapes). It raises `TaskIdError` with the allowed folders in the message. The existing message text for the store stays the same ("task id must be Agent/Tasks/<name>.md"), because store tests match it.

## Tests first

`tests/vault/test_reader.py` (notes written into `tmp_path` with the shared helpers; no git):
- `test_lists_all_three_folders_with_folder_field`
- `test_filters_by_one_status` and `test_filters_by_several_statuses`
- `test_folders_argument_limits_the_listing`
- `test_newest_updated_first` (`os.utime`), with ties ordered by id
- `test_read_archived_note` and `test_read_inbox_note`; `test_read_section_of_archived_plan`
- `test_read_missing_note_raises_file_not_found`
- `test_bad_ids_are_refused` (parametrised): `Agent/Tasks/../x.md`, `/etc/passwd`, `Agent/Other/x.md`, `Agent/Tasks/sub/x.md`, `Agent/Tasks/.hidden.md`, `Agent/Tasks/x.txt`, `Agent\\Tasks\\x.md`
- `test_symlink_escape_is_refused`: `Agent/Tasks/evil.md` → a file outside the vault
- `test_broken_note_is_skipped_and_reported`: an unparseable note is in `skipped`, and the others are still listed
- `test_reader_changes_nothing`: snapshot (path → bytes, mtime) of a vault with a `new` inbox note, a `planned` task and an archived note; then `list`, `read` of each and `read_section` → the snapshot is identical, and the inbox note is still in the Inbox
- `test_reader_has_no_write_methods`: none of `update`, `append_section`, `poll`, `archive`, `touched_paths` exist
- `test_missing_folders_are_fine`: an empty vault → `[]`

Store regression: all 33 existing `test_store.py` tests pass unchanged, apart from the import lines.

## Spec updates

- `specs/monitoring.md` (Data sources): "It reads the vault through `MarkdownTaskReader` (core ≥ 0.1.0), read-only, never `TaskStore`."
- `specs/core.md` (package layout or vault section): one line on `MarkdownTaskReader` and `TaskEntry`.
- Re-read right before editing (021 and 024 edit specs at the same time).

## Risks and [Guess]es

- [Guess] `updated` = file mtime, not a frontmatter field. Obsidian or git checkout can touch mtimes, which is fine for "recently changed" ordering.
- [Guess] The task's optional `tz` parameter is dropped (see above).
- No `Protocol` (one implementation), as the task says.
- 025 will change `MarkdownTaskStore.poll()`/`archive()` after this merges; keeping the helpers module-level keeps that diff small.

## Open questions for the reviewer

None.
