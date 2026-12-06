# Plan 007 — Markdown-folder TaskSource and TaskStore

## Decisions (owner review)

1. Archive age = file mtime (option A).
2. The untracked/uncommitted inbox-note commit failure is out of scope; a follow-up task will handle it. The PR lists it as a known issue.
3. `append_section` keeps replacing the section body.
4. New scope: `read_section(task_id: str, section: str) -> str | None` on `MarkdownTaskStore`, delegating to `note.read_section`. Task 012 adds it to the `TaskStore` Protocol in `interfaces.py`. 007 does **not** edit `interfaces.py`, to avoid a merge conflict.

All other [Guess]es are accepted.

## Summary

Add `MarkdownTaskStore`, the Phase 1 file adapter over the vault clone's `Agent/` folder. It implements `TaskSource.poll` and `TaskStore.get` / `update` / `append_section` (task 002). All note text logic stays in `vault/note.py` (task 005); this class only reads, writes and moves files. It also archives finished tasks after 7 days, and records every vault-relative path it changed so the poller (task 015) can commit exactly those through `VaultSync.commit` (task 006). It never touches anything outside `Agent/`.

Work happens in a separate worktree (`/private/tmp/.../core-007`) on branch `007-markdown-task-store`, branched from `origin/develop` (001–006 merged). Other tasks run in parallel in other worktrees; files are staged by explicit path only.

## Steps

1. Write `tests/vault/test_store.py` (below). Run it and see it fail on `ImportError`.
2. Implement `src/claudechestra/vault/store.py`, one group of tests at a time:
   1. id validation and file read (`get`)
   2. atomic write (`update`, `append_section`) and touched-path tracking
   3. inbox pickup (`poll` part 1: move, suffix on clash)
   4. task selection and corrupt-note handling (`poll` part 2)
   5. `archive`
3. Protocol conformance test (assign to `TaskSource` / `TaskStore` variables, checked by mypy).
4. `make check` plus a coverage run (`uv run pytest --cov=claudechestra.vault.store --cov-report=term-missing`; `pytest-cov` is added as a dev dependency if missing). Commit: tests+code, then spec note.
5. Spec update in the workspace `specs/task-lifecycle.md` (outside this repo, see below).
6. Push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/vault/store.py`
- `tests/vault/test_store.py`

No changes to `note.py`, `interfaces.py`, `models.py`, or dependencies, unless the owner picks option B for the archive age (see Open questions). That option would also change `note.py` and its tests.

### `store.py` interface

```python
AGENT = "Agent"
INBOX, TASKS, ARCHIVE = "Agent/Inbox", "Agent/Tasks", "Agent/Archive"
ARCHIVE_AFTER = timedelta(days=7)

class TaskIdError(ValueError): ...          # id outside Agent/Tasks/, traversal, not .md

@dataclass(frozen=True)
class SkippedNote:
    path: str      # vault-relative
    reason: str    # NoteFormatError / UnicodeDecodeError message

class MarkdownTaskStore:
    def __init__(self, vault: Path, clock: Callable[[], datetime]) -> None
    # TaskSource
    def poll(self) -> list[Task]
    @property
    def skipped(self) -> list[SkippedNote]          # from the last poll()/archive()
    # TaskStore
    def get(self, task_id: str) -> Task
    def update(self, task_id: str, *, status=None, run_id=None, plan_sha=None) -> None
    def append_section(self, task_id: str, section: str, text: str) -> None
    def read_section(self, task_id: str, section: str) -> str | None   # 012 adds it to the Protocol
    # housekeeping
    def archive(self, now: datetime | None = None) -> list[str]   # new vault-relative paths
    def touched_paths(self) -> list[str]
    def reset_touched(self) -> None
```

### Behaviour

- **Task id** = vault-relative POSIX path (as `specs/task-lifecycle.md` Ids). `get`, `update` and `append_section` accept only `Agent/Tasks/<name>.md`, one level with no subfolders. Anything else raises `TaskIdError` before any I/O: `..` segments, absolute paths, backslashes, empty segments, another folder, or no `.md`. As an extra guard, the resolved path must still be inside `vault/Agent/Tasks` after symlinks are resolved. The full path jail is task 009; this is only the store's own guard. [Guess] that store operations only need `Agent/Tasks/`. Archived and inbox notes are never addressed by id.
- **Reading**: `path.read_text(encoding="utf-8", newline="")`, so `\r\n` reaches `note.py` unchanged (005 keeps CRLF). `get` raises `FileNotFoundError` for a valid id with no file.
- **Atomic write**: `tempfile.NamedTemporaryFile(dir=<same folder>, prefix=".", suffix=".tmp", delete=False)`. Write bytes encoded as UTF-8, flush, `os.fsync`, then `os.replace` onto the target. The temp file is removed if anything fails. If the new text is identical to the old, nothing is written and nothing is marked as touched (so the orchestrator can call `update` freely).
- **`update`**: `set_fields(text, status=…, run_id=…, plan_sha=…)`, then an atomic write.
- **`append_section`**: `section` must be `"Plan"` or `"Result"` (else `ValueError`). Then `replace_section`, then an atomic write. [Guess] The name says "append", but per its docstring ("write text under a section") it **replaces** the section body. A re-plan must replace the old plan, and the plan hash covers the whole section. See Open questions.
- **`read_section`**: `section` must be `"Plan"` or `"Result"` (else `ValueError`). Returns `note.read_section(text, section)`: the raw text, or `None` if the heading is missing.
- **`poll`**:
  1. Inbox pickup: for each `Agent/Inbox/*.md` (top level only, sorted, dotfiles ignored), parse it. If `status == new`, move it to `Agent/Tasks/` under the same name with `os.rename`. If that name is taken, it adds `-2`, `-3`, … before `.md` (`foo.md` → `foo-2.md`) [Guess on the format]. It never overwrites: it checks the target first, and the agent is the only writer during a cycle. Both paths are recorded as touched. Notes with any other status, or that fail to parse, stay in the Inbox. Parse failures go to `skipped`.
  2. Selection: for each `Agent/Tasks/*.md` (sorted), parse it and return those with status `new`, `approved`, `rejected` or `running`. `planned`, `done` and `failed` are not returned. A parse failure (`NoteFormatError`, `UnicodeDecodeError`) goes to `skipped` and is logged through `logging.getLogger(__name__)` at WARNING. It never stops the poll.
  - `skipped` is reset at the start of each `poll()`.
- **`archive(now=None)`**: `now` defaults to `clock()`. Each `Agent/Tasks/*.md` with status `done`, `failed` or `rejected` whose age exceeds 7 days moves to `Agent/Archive/` (created if missing), with the same suffix rule on a clash. It returns the new paths and records both sides as touched. Age is measured from the file mtime under option A, or from the `updated` field under option B (see Open questions). Unparseable notes are left alone and reported in `skipped`.
- **`touched_paths()`**: vault-relative paths changed since the last `reset_touched()`, in first-touch order, without duplicates. A move lists the old and the new path. `reset_touched()` clears the list. The poller calls it after a successful commit.
- Only `Agent/Inbox`, `Agent/Tasks` and `Agent/Archive` are ever listed, read or written.

## Tests first (`tests/vault/test_store.py`)

Real files under `tmp_path`, no mocks. A small helper writes a note with given frontmatter. The clock is a lambda returning a fixed datetime. Ages are set with `os.utime` (option A).

Inbox / poll:
- `test_inbox_new_note_is_moved_and_returned`: the inbox note is gone, `Agent/Tasks/x.md` has byte-identical content, and the returned task's `id == "Agent/Tasks/x.md"`.
- `test_inbox_note_with_other_status_is_left_alone` (e.g. `planned`): not moved, not returned, not touched.
- `test_inbox_name_clash_gets_suffix_and_overwrites_nothing`: `Tasks/x.md` already exists, so the inbox note lands at `x-2.md`. A third clash lands at `x-3.md`. The original is unchanged.
- `test_inbox_subfolders_and_non_md_files_ignored`.
- `test_poll_returns_actionable_statuses_only`: one note per status. The result is exactly new / approved / rejected / running.
- `test_corrupt_note_does_not_stop_poll`: a note with no frontmatter, one with bad YAML and one with invalid UTF-8 sit next to a good one. The good one is returned, and the other three show up in `skipped` with reasons.
- `test_corrupt_inbox_note_stays_in_inbox`.

get / update / append_section:
- `test_update_then_get_round_trip`: the status, run_id and plan_sha set are read back.
- `test_update_preserves_owner_text`: uses the 005 fixture `owner_keys.md` (and `iphone_crlf.md` for CRLF). Only the changed field lines differ.
- `test_update_without_change_writes_nothing`: `update(id)` with all `None`, or with the current values, leaves the mtime unchanged and touched empty.
- `test_append_section_writes_plan_and_result`: read back with `note.read_section`. A second call replaces the body.
- `test_append_section_rejects_unknown_section`.
- `test_read_section_returns_raw_text_or_none`: after `append_section`, returns what `note.read_section` returns. A note without `## Result` gives `None`. An unknown section raises `ValueError`. A bad id raises `TaskIdError`.
- `test_write_is_atomic_no_temp_left`: no leftover `.tmp` files after a write. When the write fails (content with a `##` heading gets a `ValueError` from `note.py`), the original file is byte-identical and nothing is left over.
- `test_get_missing_raises_file_not_found`.
- `test_task_id_traversal_raises`, parametrised over `../x.md`, `Agent/Tasks/../../KB/x.md`, `/abs/Agent/Tasks/x.md`, `Agent/Inbox/x.md`, `KB/x.md`, `Agent/Tasks/sub/x.md`, `Agent/Tasks/x.txt` and `Agent\\Tasks\\x.md`. Each raises `TaskIdError` for `get`, `update` and `append_section`.
- `test_symlink_out_of_tasks_raises`: `Agent/Tasks/link.md` points to a file outside the vault, so `get` and `update` raise and the outside file is untouched.

archive:
- `test_archive_moves_only_old_finished_tasks`: done/failed/rejected notes older than 7 days are moved. Ones 6 days old are not. Every other status, however old, is not.
- `test_archive_uses_injected_clock`: the same files with the clock at now+8d and now+6d.
- `test_archive_name_clash_gets_suffix`.

touched paths:
- `test_touched_paths_lists_both_sides_of_move` (inbox pickup and archive).
- `test_touched_paths_dedup_and_reset`.

Protocols:
- `test_conforms_to_protocols`: `source: TaskSource = store`, `tasks: TaskStore = store`. mypy checks this in `make typecheck`. Once 012 merges, the same assignment covers `read_section`.

## Spec updates

Specs live in the workspace (`claudechestra/specs/`, outside this repo), so these edits are made there, not in the PR:
- `task-lifecycle.md` Vault: inbox notes with `status: new` move to `Agent/Tasks/` under the same name, with `-2`, `-3`, … on a clash. The rule for when a note is archived (option A or B, as decided).
- If option B: add `updated` to the agent-owned fields in the Task note format rules.

## Risks and [Guess]es

- [Guess] Archive age from file **mtime** (option A, recommended; see Open questions).
- [Guess] Clash suffix format `name-2.md`.
- [Guess] `append_section` replaces the section body.
- [Guess] Task ids are limited to `Agent/Tasks/<name>.md`.
- [Guess] Corrupt notes are reported via a `skipped` property plus a WARNING log. `poll()` keeps the Protocol signature `-> list[Task]`.
- **Risk, untracked moves vs `VaultSync.commit`.** `git add -A -- <path>` fails with `pathspec did not match` (exit 128, checked) when a path neither exists nor is tracked. If the owner creates an inbox note on the Mac and does not commit it, the agent moves it. The old inbox path then appears in `touched_paths` but was never tracked, so `commit` raises `GitError`. The same applies to a note created and archived within one cycle (unlikely). Also, moving an uncommitted owner note means the agent commits the owner's content, which `task-lifecycle.md` Git sync says not to do. This store cannot see git. The cleanest fix seems to be in 006/015: `VaultSync.commit` drops paths that are neither on disk nor tracked (`git ls-files --error-unmatch`). Not changed here, see Open questions.
- Risk: a fresh clone (or a `git pull` that rewrites the file) resets mtime, so archiving waits up to 7 more days. This is harmless: it only delays.
- Risk: `os.rename` within one folder tree is atomic on APFS. The vault is one filesystem.

## Open questions for the reviewer

1. **Archive age: A or B?**
   - **A, file mtime (recommended).** No format change. A status the owner sets (e.g. `rejected` on the phone) arrives through `git pull`, which rewrites the file, so its mtime is the time it was picked up. Agent writes set the mtime too. A clone or checkout only delays archiving. 018's "clock moves 8 days" still works, since the real mtime is "now" and the injected clock is now+8d.
   - **B, an `updated` frontmatter field** stamped by the store (injected clock) on every status change. This needs `note.set_fields` to support `updated`, plus a spec change. It also misses owner-set `rejected`: the agent never writes that status, so `updated` would still hold the planning time and the note could be archived right away. Fixing that means stamping on first sight in `poll`, which adds more writes.
2. **Untracked-path commit failure** (Risk above): fix in `VaultSync.commit` (006 follow-up) or in the poller (015)? Separately, should the store skip inbox notes the owner has not committed yet? That needs git knowledge the store does not have.
3. `append_section` replaces rather than appends. OK, or rename it in the Protocol (`write_section`) in a separate task?
