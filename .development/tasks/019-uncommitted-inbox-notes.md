# 019 — Leave uncommitted inbox notes alone

## Context

The owner can create a task note on the Mac directly in the vault clone the agent works in. Until it is committed, `Agent/Inbox/<name>.md` is untracked (or, if edited after a commit, has uncommitted changes). Found while planning task 007:

1. `MarkdownTaskStore.poll()` (task 007) moves the note to `Agent/Tasks/` and reports both paths as touched.
2. `VaultSync.commit()` (task 006) runs `git add -A -- <paths>`. For the old inbox path, which is neither on disk nor tracked, git exits 128 ("pathspec did not match") and `commit` raises `GitError`. The cycle's commit fails, and keeps failing while that path stays in the touched list.
3. If the commit got through, the agent would commit the owner's note under its own name. `../specs/task-lifecycle.md` (Git sync) says the agent never commits the owner's uncommitted edits.

Phone notes are not affected: they arrive by pull, already committed.

Depends on 006 (merged) and 007 (in progress; implement this after 007 merges). Specs: `../specs/task-lifecycle.md` (Vault, Git sync), `../specs/safety.md`.

## Reasoning

Two fixes, each covering a different part:

- **Store: pick up only committed inbox notes.** This fixes the cause (point 3). The store stays git-unaware: it gets a predicate injected through its constructor, and `VaultSync` provides the git implementation. An uncommitted note simply waits in the Inbox until the owner commits it (Obsidian Git on the desktop auto-commits), then is picked up on the next poll.
- **`VaultSync.commit`: skip paths that are neither on disk nor tracked.** This is a safety net for point 2. Such a path has nothing to stage, so skipping it is correct, and a cycle's commit can no longer be blocked by one stale path. It does not widen what can be committed: the `allowed_prefixes` check still runs on every path first.

Options considered:
- Only the commit fix: stops the crash but still commits the owner's note as the agent. Rejected.
- Moving the check into the poller (015): the poller would have to know which notes the store is about to move. The store owns the move, so the filter belongs there.
- `git status` once per cycle for the whole Inbox instead of per note: faster, but Inbox notes are few. Per-path check is simpler; revisit if it shows up in timings.

## Implementation

### Files

```
src/claudechestra/vault/git.py      # VaultSync.is_committed, commit skips gone+untracked paths
src/claudechestra/vault/store.py    # MarkdownTaskStore takes is_committed
tests/vault/test_git.py
tests/vault/test_store.py
```

### `VaultSync.is_committed(path: str) -> bool`

True when `path` is tracked and has no uncommitted changes, staged or not:
- tracked: `git ls-files --error-unmatch -- <path>` exits 0;
- clean: `git status --porcelain -- <path>` prints nothing.

Same path validation as `commit` (`_check_path` rules for `..`, absolute paths), but no `allowed_prefixes` restriction since it only reads.

### `VaultSync.commit` change

Before `git add`, drop every path that does not exist on disk and is not tracked (`git ls-files -- <path>` prints nothing). If no paths are left, return False. All paths are still checked against `allowed_prefixes` before anything else, including the dropped ones.

### `MarkdownTaskStore(vault, clock, *, is_committed: Callable[[str], bool])`

- Required keyword argument, no default, so the composition root (017) has to wire it explicitly: `is_committed=sync.is_committed`. [Guess] required rather than defaulting to "always true".
- `poll()` moves an inbox note only if `is_committed("Agent/Inbox/<name>.md")` is true. Otherwise it leaves the note untouched, does not report it as touched, and does not return it.
- Existing 007 tests pass `is_committed=lambda _: True`; a small named helper in `tests/fakes.py` if more than one test file needs it.

### Tests to write first

Real temp repos (the 006 fixture: bare remote plus "mac" and "phone" clones), no mocks.

`test_git.py`:
- `is_committed` is false for an untracked file, false for a tracked file with unstaged edits, false for one with staged edits, true for a clean tracked file.
- `is_committed` refuses `../x` and absolute paths.
- Reproduces the bug: create untracked `Agent/Inbox/a.md`, move it to `Agent/Tasks/a.md` on disk, `commit(["Agent/Inbox/a.md", "Agent/Tasks/a.md"], ...)` no longer raises and commits only the new path.
- A tracked file that was deleted is still committed as a deletion (the skip only applies to untracked paths).
- A path outside `allowed_prefixes` still raises `SyncSafetyError`, even when it is gone and untracked.
- `commit` with only gone, untracked paths returns False and makes no commit.

`test_store.py`:
- With a predicate that returns false for one inbox note: that note stays in `Agent/Inbox/`, is not in `touched_paths()`, and is not returned; another committed note in the same poll is moved as before.
- The note is picked up on a later poll once the predicate returns true.

End to end in `test_store.py` (or `tests/vault/test_inbox_pickup.py`), using `VaultSync.is_committed` on the "mac" clone:
- An untracked note in the Inbox is not moved; after the owner commits it, the next poll moves it, and `VaultSync.commit(store.touched_paths(), ...)` succeeds with author `agent`.
- A note pushed from the "phone" clone and pulled is picked up on the first poll.

## Acceptance criteria

- All tests above pass; the bug-reproduction test fails before the fix.
- `make check` passes; coverage of the changed code in `git.py` and `store.py` stays at 100%.
- `../specs/task-lifecycle.md` updated in the same PR: the Inbox is picked up only once a note is committed, and an uncommitted note waits there.
- PR into `develop`.

## Out of scope

- Uncommitted owner edits to notes already in `Agent/Tasks/` (e.g. setting `status: approved` on the Mac without committing). When the agent then writes that note, its commit includes the owner's edit. Open question below; separate task if needed.
- Logging or notifying that a note is waiting to be committed.
- Wiring `is_committed` in the composition root (task 017).

## Open questions

- Should the agent also hold off on `Agent/Tasks/` notes with uncommitted owner edits? Same mechanism (`is_committed`) would work, but the orchestrator then skips the note until the owner commits, which delays approvals made on the Mac. Recommend: decide when task 015/017 are wired and the Mac workflow is tried for real.
