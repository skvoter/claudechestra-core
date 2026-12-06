# Plan 019 — Leave uncommitted inbox notes alone

## Decisions (owner review)

1. `Agent/Tasks/` notes with uncommitted owner edits stay out of scope. The PR lists this as a known open item.
2. Replace `test_commit_unknown_path_raises_git_error` as described, and keep the `GitError` branch covered.
3. One `git ls-files -z` call for all paths in `commit` is fine.

All [Guess]es are accepted.

## Summary

An inbox note the owner creates on the Mac but has not committed yet breaks the cycle today: `MarkdownTaskStore.poll()` moves it and reports both paths as touched, then `VaultSync.commit()` runs `git add -A -- Agent/Inbox/<name>.md` on a path that is neither on disk nor tracked, git exits 128 and `commit` raises `GitError` on every cycle. Had the commit gone through, the agent would have committed the owner's note under its own name, which `specs/task-lifecycle.md` (Git sync) forbids.

Two fixes:

1. **Store:** `MarkdownTaskStore` gets a required `is_committed: Callable[[str], bool]` predicate and moves an inbox note only when it returns true. The store stays git-unaware. `VaultSync.is_committed` is the git implementation.
2. **Safety net in `VaultSync.commit`:** before `git add`, drop paths that are neither on disk nor tracked. The `allowed_prefixes` check still runs on every path first, the dropped ones included.

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-019` on branch `019-uncommitted-inbox-notes`, branched from `origin/develop` (006 and 007 merged). Files are staged by explicit path only.

## Steps

1. **`VaultSync.is_committed` tests** in `tests/vault/test_git.py`. Run them and see them fail on `AttributeError`.
2. **Implement `is_committed`** in `git.py`:
   - Split `_check_path` into `_check_shape(path)` (no leading `/`, no empty, `.` or `..` parts) and the prefix check. `commit` keeps calling both; `is_committed` calls only `_check_shape`.
   - Tracked: `git ls-files --error-unmatch -- <path>` exits 0. Clean: `git status --porcelain -- <path>` prints nothing (`_checked`, so a git failure raises `GitError`).
3. **Bug-reproduction and skip tests for `commit`** in `test_git.py`. See the reproduction test fail with `GitError` before the fix.
4. **Implement the skip** in `VaultSync.commit`:
   - Check every path (shape and prefix) first, as today.
   - Then one `git ls-files -z -- <paths>` call lists the tracked paths. Keep a path if it is tracked or `(repo / path)` exists (`os.path.lexists`, so a symlink counts as present). Drop the rest.
   - No paths left: return False. Otherwise `add`, `diff --cached --quiet` and `commit` run on the remaining paths, as today.
5. **Update the existing test `test_commit_unknown_path_raises_git_error`** (see Risks): it asserts the old behaviour. It becomes `test_commit_only_gone_untracked_paths_returns_false`. The `GitError` path is still covered by a new test that uses a nonexistent repo dir, or the git error raised inside the `_checked` helper by another existing test. Coverage of `_checked`'s raise is checked in step 9.
6. **Store tests** in `tests/vault/test_store.py`: the new predicate tests, and existing constructions (the `store` fixture and `test_archive_default_now_comes_from_clock`) pass `is_committed=lambda _: True`, through a module-level `always_committed` helper. Only `test_store.py` builds the store, so no helper in `tests/fakes.py` (task says only "if more than one test file needs it").
7. **Implement the store change**: `__init__(self, vault, clock, *, is_committed)`. In `poll()`, an inbox note is moved only if it parses, has `status: new`, and `is_committed(rel)` is true. The predicate is checked after parsing, so git is asked only about `new` notes. A not-yet-committed note is not moved, not touched, not returned, and not listed in `skipped` (it is not unreadable, only waiting).
8. **End-to-end tests** in a new `tests/vault/test_inbox_pickup.py`, using the `vaults` fixture with `MarkdownTaskStore(vaults.mac, ..., is_committed=VaultSync(vaults.mac).is_committed)`. A separate file keeps `test_store.py` free of git.
9. `make check`, then `uv run pytest --cov=claudechestra.vault --cov-report=term-missing`. Changed code in `git.py` and `store.py` must be at 100%.
10. **Spec update** in `/Users/skvoter/code/claudechestra/specs/task-lifecycle.md` (outside the repo, listed in the PR description). Re-read right before editing; small Edit-tool edits only.
11. Commits: (a) `VaultSync` tests and code, (b) store tests and code plus e2e tests. Push with `git push -u origin 019-uncommitted-inbox-notes`, then open a PR into `develop`.

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/vault/git.py` | New `VaultSync.is_committed(path: str) -> bool`. `commit` drops gone, untracked paths. `_check_path` is split into shape and prefix checks. |
| `src/claudechestra/vault/store.py` | `MarkdownTaskStore.__init__(vault, clock, *, is_committed: Callable[[str], bool])`. `poll()` filters inbox notes with it. Module docstring mentions the predicate. |
| `tests/vault/test_git.py` | New tests. `test_commit_unknown_path_raises_git_error` is replaced. |
| `tests/vault/test_store.py` | New predicate tests. Existing constructions pass `always_committed`. |
| `tests/vault/test_inbox_pickup.py` | New: end-to-end tests with real git. |
| `specs/task-lifecycle.md` (workspace) | Inbox rule and Git sync bullet. |

No interface (`interfaces.py`) change: `is_committed` is a constructor argument, not part of `TaskSource`/`TaskStore`. No new dependencies.

## Tests first

All tests use real temp repos (the `vaults` fixture: bare remote plus "mac" and "phone" clones) or plain lambdas as predicates. No `unittest.mock`, no markers needed (git is already required by the 006 tests).

`tests/vault/test_git.py`:
- `test_is_committed_false_for_untracked`: new file `Agent/Inbox/a.md` → False.
- `test_is_committed_false_for_unstaged_edit`: modify the tracked `Agent/Tasks/.gitkeep` → False.
- `test_is_committed_false_for_staged_edit`: modify and `git add` → False.
- `test_is_committed_false_for_staged_new_file`: `git add` a new file without committing → False (tracked but not clean).
- `test_is_committed_true_for_clean_tracked`: file committed via `owner_commit` → True.
- `test_is_committed_false_for_missing_path`: nonexistent path → False.
- `test_is_committed_allows_paths_outside_prefixes`: `README.md` (committed) → True. It only reads.
- `test_is_committed_refuses_bad_paths`, parametrized over `../x`, `/etc/passwd`, `Agent/../README.md`, `Agent//x.md`: raises `SyncSafetyError`.
- `test_commit_skips_untracked_moved_inbox_note` (bug reproduction): untracked `Agent/Inbox/a.md` moved on disk to `Agent/Tasks/a.md`. `commit(["Agent/Inbox/a.md", "Agent/Tasks/a.md"], ...)` returns True, and the last commit's `--name-only` is exactly `Agent/Tasks/a.md`. Fails with `GitError` before the fix.
- `test_commit_tracked_deletion_still_committed`: the existing `test_commit_deletion` and `test_commit_move` already cover this. They stay and must still pass. Plus one explicit case: a tracked file deleted and committed together with a gone, untracked path → the deletion is committed.
- `test_commit_gone_untracked_outside_prefix_still_refused`: `commit(["Agent/x.md", "Other/gone.md"])` with both gone and untracked → `SyncSafetyError`, HEAD unchanged.
- `test_commit_only_gone_untracked_paths_returns_false` (replaces `test_commit_unknown_path_raises_git_error`): returns False, HEAD unchanged.

`tests/vault/test_store.py`:
- `test_uncommitted_inbox_note_waits`: the predicate is false for `Agent/Inbox/a.md` and true for `Agent/Inbox/b.md`. After `poll()`, `a.md` stays in the Inbox unchanged and is not in `touched_paths()`, not in the returned tasks and not in `skipped`. `b.md` is moved and returned as before.
- `test_waiting_inbox_note_picked_up_once_committed`: a mutable set drives the predicate. First poll leaves the note. After the path is added to the set, the next poll moves it.
- `test_predicate_asked_only_for_new_inbox_notes`: the predicate records its calls. A `status: approved` inbox note and a corrupt one are never passed to it. Pins the order "parse, then ask".

`tests/vault/test_inbox_pickup.py` (real git, `vaults.mac`):
- `test_uncommitted_mac_note_waits_then_is_picked_up`: write an untracked `Agent/Inbox/a.md` with `status: new`. `poll()` → not moved, `touched_paths()` empty. The owner commits it (`owner_commit`). `poll()` → moved. `VaultSync.commit(store.touched_paths(), "pick up")` returns True. Last commit author is `agent`, and the working tree is clean for `Agent/`.
- `test_phone_note_picked_up_on_first_poll`: `owner_commit` the note in `vaults.phone`, push, then `VaultSync(vaults.mac).pull()`. The first `poll()` moves it, and the commit succeeds with author `agent`.

## Spec updates

`/Users/skvoter/code/claudechestra/specs/task-lifecycle.md`:
- Folder rules, Inbox bullet: add "Only committed inbox notes are picked up: a note that is untracked or has uncommitted changes waits in the Inbox until the owner commits it (Obsidian Git on the desktop auto-commits), so the agent never commits the owner's note as its own."
- Git sync bullet: add that `VaultSync.commit` skips touched paths that are neither on disk nor tracked (nothing to stage), after the prefix check.

No change to `specs/safety.md`: the prefix rule is unchanged.

## Risks and [Guess]es

- **[Guess] (from the task) `is_committed` is a required keyword argument with no default**, so the composition root (017) has to wire `is_committed=sync.is_committed` explicitly. Defaulting to "always true" would bring the bug back silently.
- **[Guess] `is_committed` refuses bad paths with `SyncSafetyError`** (same exception as `commit`) rather than `ValueError`, so callers handle one exception type for path refusals.
- **[Guess] a waiting note is not reported in `skipped`.** `skipped` means "unreadable". Logging or notifying about waiting notes is out of scope per the task. A `log.debug` line is the most I would add.
- **[Guess] one `git ls-files -z` call for the whole path list in `commit`**, rather than one call per path as the task text suggests (`git ls-files -- <path>` per path). Same semantics, fewer subprocesses. The per-path form is the fallback if review prefers it.
- **Existing test contradicts the new behaviour:** `test_commit_unknown_path_raises_git_error` asserts that committing a nonexistent, untracked `Agent/Tasks/missing.md` raises `GitError`. After this change it returns False. The plan replaces that test. `GitError` stays reachable for real git failures (e.g. a broken repo), and the coverage check verifies `_checked`'s raise branch is still hit by another test. If not, I add one that uses a non-repo directory.
- **Gitignored inbox notes are never picked up** (not tracked → `is_committed` is False). That is correct, but it is a silent wait if the owner ever ignores `Agent/Inbox/`. Noted only.
- **Cost:** two git subprocesses per `new` inbox note per poll, and one extra `ls-files` per commit. Inbox notes are few. The task already accepts this and says to revisit if timings show it.
- **Mac edits to an already-tracked inbox note** (committed, then edited without committing) also wait until committed. This follows from "tracked and clean" and matches the task.
- **Parallel work:** 016 reads `VaultSync` but does not change it, so there is no textual conflict expected in `git.py`. 010/014 do not touch `vault/`. The spec file is edited concurrently by other agents, so it gets small targeted edits only.

## Open questions

1. **(From the task, deferred)** Should the agent also hold off on `Agent/Tasks/` notes with uncommitted owner edits (e.g. `status: approved` set on the Mac and not yet committed)? Today the agent's next write to that note would commit the owner's edit as `agent`. The same `is_committed` predicate would work, but it delays Mac approvals until the owner commits. The task recommends deciding when 015/017 are wired. This plan does not change it.
2. OK to replace `test_commit_unknown_path_raises_git_error` as described above?
3. OK with the single `ls-files` call ([Guess] above) instead of one call per path?
