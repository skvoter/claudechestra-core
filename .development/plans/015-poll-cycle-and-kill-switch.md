# Plan 015 — Poll cycle and kill switch

## Decisions (owner review)

1. The explicit `kb_paths` argument on `VaultSync.commit` is accepted: only `KB/<module id>/...md`, only through `kb_paths`.
2. A path the agent may not commit fails the whole commit loudly: `SyncSafetyError` is caught by `AgentCommitter`, logged at ERROR, notified as `SYNC_ERROR`, and the touched paths are kept (never silently dropped). The cycle still finishes (push runs), so the next cycle runs. A test checks that a disallowed path produces the notice and no commit.
3. `LocalRunner.reset_touched()` is added (one method and its test only; 011 is editing `runner/local.py`).
4. A paused cycle does nothing after the pull: no poll, no commit, no push, not even leftover commits.

All [Guess]es are accepted.

## Summary

One poll cycle as a plain method, driven by tests against real temp git repos (bare remote + "mac" + "phone" clones from `tests/conftest.py`):

1. `sync.pull()`. On failure: append a note to `Agent/Logs/sync-<date>.md`, notify, skip to 6.
2. `Agent/STOP.md` exists: report `paused`, do nothing else (kill switch).
3. `store.poll()`; `handler.handle(task)` for each; an exception from one task is logged and recorded, the others still run.
4. `store.archive(now)`.
5. Commit everything the agent touched: task notes (store), run logs (seam for 011), KB writes by skills (seam for `LocalRunner`), and the poller's own sync notes.
6. `sync.push()`; failure is fine, retried next cycle.

Plus `checkpoint()` (commit touched + push) for the orchestrator before a run, so `running` is on the remote before the run starts.

Follow-ups assigned to this task:

- **KB writes** are committed. `VaultSync.commit` gets an explicit `kb_paths` argument: only paths passed there may be under `KB/`, and only as `KB/<module id>/...`. The ordinary `paths` argument stays `Agent/`-only, so a store or log path can never smuggle a KB path in.
- **Run logs** (`Agent/Logs/<run_id>.md`) are committed through a small seam: the composition root (017) records each `RunLog.path` into a `RecordedPaths` and hands it to the committer. No dependency on 011's code.
- **Kill switch** does not interrupt a run in progress (accepted by the owner, `specs/safety.md`).

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-015` on branch `015-poll-cycle-and-kill-switch` (from `origin/develop`). Files are staged by explicit path only.

## Design

### Wiring without a cycle

The orchestrator needs `checkpoint` at construction, and the poller needs the orchestrator. To avoid a circular build, committing lives in its own small class, `AgentCommitter`, built first:

```
committer = AgentCommitter(sync, agent=[store, run_logs], kb=runner, notifier=...)
orchestrator = Orchestrator(..., checkpoint=committer.checkpoint)
poller = Poller(sync=sync, store=store, handler=orchestrator, committer=committer, ...)
```

### `src/claudechestra/poller.py` (new)

```python
class TouchedPaths(Protocol):
    """Something that records vault-relative paths it changed, for committing."""

    def touched_paths(self) -> list[str]: ...
    def reset_touched(self) -> None: ...


class RecordedPaths:
    """A plain ``TouchedPaths``: ``add(path)`` records; used for run logs (017) and sync notes."""

    def add(self, path: str) -> None: ...
    def touched_paths(self) -> list[str]: ...
    def reset_touched(self) -> None: ...


class TaskHandler(Protocol):
    def handle(self, polled: Task) -> None: ...  # Orchestrator satisfies it


class AgentCommitter:
    def __init__(
        self,
        sync: VaultSync,
        *,
        agent: Sequence[TouchedPaths],  # paths under Agent/ (store, run logs, sync notes)
        kb: Sequence[TouchedPaths],  # KB writes by skills (LocalRunner)
        notifier: Notifier,
        clock: Callable[[], datetime],
    ) -> None: ...

    def commit(self, message: str) -> bool:
        """Commit all touched paths as the agent; reset the sources only on success.

        Returns True if a commit was made. A ``GitError`` is logged and notified
        (``SYNC_ERROR``); sources keep their paths so the next cycle retries.
        """

    def checkpoint(self) -> None:
        """``commit("agent: checkpoint before run")`` then ``sync.push()``."""


@dataclass(frozen=True)
class CycleReport:
    pull: SyncResult
    paused: bool = False
    handled: tuple[str, ...] = ()  # task ids handled without an exception
    failed: tuple[tuple[str, str], ...] = ()  # (task id, error) for handler exceptions
    archived: tuple[str, ...] = ()
    committed: bool = False
    push: SyncResult | None = None  # None when paused


class Poller:
    def __init__(
        self,
        *,
        sync: VaultSync,
        store: MarkdownTaskStore,
        handler: TaskHandler,
        committer: AgentCommitter,
        sync_notes: RecordedPaths,  # also one of the committer's `agent` sources
        notifier: Notifier,
        vault: Path,
        clock: Callable[[], datetime],
    ) -> None: ...

    def run_cycle(self) -> CycleReport: ...
```

- `sync` and `store` are the concrete `VaultSync` / `MarkdownTaskStore`: there is one implementation each, and every poller test uses the real ones on temp repos. `TaskHandler` is a Protocol because a test needs a handler that raises for one task.
- `TouchedPaths` is the seam for "things with touched paths". `MarkdownTaskStore` already satisfies it. `LocalRunner` gets a `reset_touched()` (see below) and then satisfies it too. Neither is imported by `poller.py` for this.
- Commit message: from the status changes seen in the cycle. Before `handle`, the poller remembers the polled status; after, it re-reads with `store.get` and records `"<new status> <note stem>"` when it changed, e.g. `agent: planned mix-song; done render-video`. Nothing changed but paths were touched (an inbox move, an archive): `agent: sync`. [Guess] on the wording.
- Sync note on pull failure: append `- <iso time> pull failed (conflict|error): <first line of error>` to `Agent/Logs/sync-<YYYY-MM-DD>.md` (created with parents if missing), add the path to `sync_notes`. It gets committed in the next cycle whose pull succeeds. Notify `SYNC_CONFLICT` or `SYNC_ERROR`. [Guess] on format and date from the injected clock.
- Paused: logged at INFO each cycle; no poll, archive, commit or push. Pull still runs first, so the owner can create or delete `STOP.md` from the phone.
- Push failure: logged at INFO, not notified (the remote moving is normal; the next cycle pulls first). [Guess]
- `store.poll()` or `store.archive()` raising: not caught; the exception leaves `run_cycle` and the 017 loop logs it. Nothing uncommitted is lost (the store keeps touched paths). [Guess]

### `src/claudechestra/vault/git.py` (changed)

`VaultSync.commit(paths, message, *, kb_paths: Sequence[str] = ())`:

- `paths` are checked against `allowed_prefixes` as today (default `("Agent/",)`; unchanged).
- Each `kb_paths` entry must pass the shape check, start with `KB/`, have at least `KB/<module id>/<name>` (three segments) and end in `.md`. Anything else raises `SyncSafetyError` before anything is staged. [Guess] on requiring `.md` and the module folder: matches `MarkdownKnowledgeBase.write` and `ScopedKnowledgeBase`.
- Both lists are then staged and committed together as today (skip gone untracked paths, `add -A`, `diff --cached --quiet`, `commit --`).
- `KB_DIR` from `vault/kb.py` is the one source for `"KB"`.

### `src/claudechestra/runner/local.py` (changed, one method)

`LocalRunner.reset_touched()` clears `_touched`. Without it the committer would re-commit every KB note the runner ever wrote, which after an owner edit would commit the owner's uncommitted change under the agent's name.

## Steps

1. **`VaultSync` KB tests** in `tests/vault/test_git.py`; see them fail (`TypeError: unexpected keyword kb_paths`).
2. **Implement `kb_paths`** in `VaultSync.commit`.
3. **`LocalRunner.reset_touched` test** in `tests/runner/test_local.py` (after a KB-writing run, reset empties `touched_paths()`; a second run reports only its own writes); implement.
4. **`RecordedPaths` + `AgentCommitter` tests** in `tests/test_poller.py` (real repos, see below); implement.
5. **`Poller.run_cycle` tests** one by one (list below), implementing each step of the cycle as its test goes green.
6. **Checkpoint test** with the real `Orchestrator`; wire `committer.checkpoint`.
7. `make format`, `make check`, then `uv run pytest --cov=claudechestra --cov-report=term-missing`; changed code in `poller.py`, `git.py`, `local.py` at 100%.
8. **Spec updates** (outside the repo; re-read right before each small Edit).
9. Commits: (a) `VaultSync` `kb_paths`, (b) `LocalRunner.reset_touched`, (c) poller + tests, (d) plan notes if any. Push `git push -u origin 015-poll-cycle-and-kill-switch`, PR into `develop`.

## Files touched

| File | Change |
|---|---|
| `src/claudechestra/poller.py` | New: `TouchedPaths`, `RecordedPaths`, `TaskHandler`, `AgentCommitter`, `CycleReport`, `Poller`. |
| `src/claudechestra/vault/git.py` | `commit(..., *, kb_paths=())` with KB path checks. |
| `src/claudechestra/runner/local.py` | `LocalRunner.reset_touched()`. |
| `tests/test_poller.py` | New. |
| `tests/vault/test_git.py` | KB path tests. |
| `tests/runner/test_local.py` | `reset_touched` test. |
| `tests/gitrepo.py` | Maybe small helpers (e.g. `agent_commits(repo)` listing author + files of commits by `agent`) if two tests need them. |

## Tests first

All poller tests use the `vaults` fixture (real bare remote + mac + phone clones), the real `VaultSync(vaults.mac)`, the real `MarkdownTaskStore(vaults.mac, clock, is_committed=sync.is_committed)`, the real `Orchestrator` with `FakePlanner`, `FakeRunner`, `FakeNotifier` from `tests/fakes.py`. No `unittest.mock`. Skipped when `git` is missing, as in `test_git.py`.

### `tests/vault/test_git.py`

- `test_commit_kb_paths_commits_module_kb_note`: `KB/audio/a.md` via `kb_paths` is committed with an `Agent/` path in one agent commit.
- `test_commit_kb_path_in_paths_refused`: `KB/audio/a.md` in `paths` still raises `SyncSafetyError` (existing parametrized test keeps `KB/notes.md`).
- `test_commit_bad_kb_paths_refused` (parametrized): `KB/notes.md` (no module folder), `KB/audio/x.txt`, `Agent/Tasks/x.md`, `KB/../README.md`, `/KB/a/b.md`, `KBx/a/b.md`. Nothing staged, HEAD unchanged.

### `tests/runner/test_local.py`

- `test_reset_touched_forgets_kb_writes`.
- A typed assignment `kb_source: TouchedPaths = env.runner` so mypy proves `LocalRunner` (and, in `test_poller.py`, `MarkdownTaskStore`) satisfies the seam.

### `tests/test_poller.py`

- `test_new_note_from_phone_is_planned_and_pushed`: phone commits + pushes `Agent/Inbox/x.md` (`status: new`); one cycle; phone pulls and sees `Agent/Tasks/x.md` with `## Plan` and `status: planned`, inbox note gone.
- `test_kill_switch_stop_md_pauses_cycle`: phone pushes a new note and `Agent/STOP.md`; the cycle reports `paused`, the planner is not called, the note is still in the inbox, mac HEAD equals the remote's (nothing committed, nothing pushed). Then phone deletes `STOP.md` and pushes; next cycle plans the task.
- `test_pull_conflict_does_not_crash_and_next_cycle_recovers`: mac has an unpushed agent commit on `Agent/Tasks/t.md` (via `sync.commit`, as after a failed push); phone pushes a conflicting edit to the same note. The cycle reports `pull.conflict`, no rebase left in progress, `FakeNotifier` got `SYNC_CONFLICT`, `Agent/Logs/sync-<date>.md` exists. The test then resolves like the owner (`git fetch` + `git reset --hard origin/main` in mac). The next cycle processes a new phone note normally and commits the sync note.
- `test_one_task_raising_does_not_block_another`: two inbox notes; a test handler wraps the orchestrator and raises for the first id. Report lists the failure; the second task is `planned` and pushed.
- `test_agent_commits_touch_only_agent_and_declared_kb_paths`: after a full new -> planned -> (phone approves) -> running -> done flow where the fake runner writes `KB/fake/n.md` and records it in a `RecordedPaths` used as the `kb` source, and writes `Agent/Logs/<run_id>.md` recorded in the run-log `RecordedPaths`: every commit not by `owner` has author `agent` and touches only `Agent/...` or `KB/fake/n.md`; the KB note and the log are committed and on the remote. The owner's `KB/notes.md` with an uncommitted edit on the mac stays uncommitted.
- `test_running_is_pushed_before_run_starts` (checkpoint): phone approves a planned task; `FakeRunner.on_run` pulls in the phone clone and reads `status: running` there.
- `test_finished_task_is_archived_and_committed`: a `done` note older than 7 days (mtime set with `os.utime`) is moved to `Agent/Archive/` and the move is on the remote.
- `test_commit_message_lists_status_changes`: message is `agent: planned x` for a planned task.
- `test_push_rejected_is_retried_next_cycle`: phone pushes in between commit and push (via the handler wrapper), so the push is rejected; report shows `push.ok is False`; the next cycle pulls, rebases and pushes the agent commit.
- `test_commit_git_error_keeps_paths_for_next_cycle`: make `git commit` fail (e.g. a failing `pre-commit` hook in mac's `.git/hooks`), check `SYNC_ERROR` notified and `touched_paths()` kept; remove the hook, next cycle commits them.
- `RecordedPaths` unit tests: dedupe, order kept, reset.

## Spec updates (workspace `specs/`, listed in the PR)

- `task-lifecycle.md`, Git sync: the cycle order (pull -> kill switch -> poll/handle -> archive -> commit -> push), the checkpoint before a run, sync notes at `Agent/Logs/sync-<date>.md` [Guess], and that the agent also commits the KB notes skills wrote under `KB/<module id>/` (passed as `kb_paths`, never through the `Agent/` list).
- `safety.md`, Control / Kill switch: checked after the pull at the start of every cycle, so it takes effect once the owner pushes it; while paused nothing is polled, committed or pushed; does not interrupt a run in progress (already there).
- `core.md`: `poller.py` row/comment mentions `Poller.run_cycle`, `AgentCommitter` and the `TouchedPaths` seam; KB section notes `LocalRunner.reset_touched()`.

## Risks and [Guess]es

- [Guess] Commit message format `agent: <status> <note stem>; ...`, fallback `agent: sync`; checkpoint message `agent: checkpoint before run`.
- [Guess] Sync note format and name `Agent/Logs/sync-<YYYY-MM-DD>.md` (from the task), committed on the next successful cycle.
- [Guess] `kb_paths` require `KB/<module id>/<...>.md`.
- [Guess] Push failure is logged, not notified; `GitError` on commit is notified as `SYNC_ERROR`.
- [Guess] Exceptions from `store.poll()`/`archive()` propagate out of `run_cycle`; only per-task handler exceptions are contained.
- Risk: 011 is changing `runner/local.py` in parallel. My change there is one small method; a merge conflict is possible but trivial.
- Risk: `SyncSafetyError` from a bad path in any source would block every later commit (VaultSync refuses the whole commit). Plan: let it propagate like a bug (it means a source broke a core rule), logged at ERROR by 017. See open question 2.
- Risk: the conflict and push-race tests need careful git choreography; they use only real git commands on temp repos, no mocks.
- Known, unchanged (`specs/task-lifecycle.md` [Open]): an uncommitted owner edit to an `Agent/Tasks/` note (e.g. approving on the Mac without committing) is committed by the agent when it next writes that note.

## Open questions

1. KB commits: OK to add `kb_paths` to `VaultSync.commit` (explicit list, `KB/<module>/*.md` only), instead of widening `allowed_prefixes` to `KB/` for the whole commit?
2. A `SyncSafetyError` (a source reported a path it must not): propagate (cycle fails loudly until fixed), or drop the offending paths with an ERROR log so other commits still go through? Plan: propagate.
3. Adding `LocalRunner.reset_touched()` (touches 010 code, 011 in flight there): OK, or should the committer remember what it already committed instead (misses a note rewritten in a later run)?
4. Should `paused` cycles still push commits left over from before the pause (e.g. after a failed push)? Plan: no, "do nothing else" as the task says.

## Implementation notes

- Small additions beyond the plan, no design change:
  - `EventKind.PAUSED` / `RESUMED` already existed; the poller notifies each once when the kill switch turns on or off.
  - `STOP_FILE` moved to `poller.py`; `doctor.py` imports it (one source).
  - `AgentCommitter.push()` logs a failed push; both `checkpoint()` and the cycle use it.
  - `AgentCommitter.commit` also catches `subprocess.TimeoutExpired` from git, like `GitError`.
- Not done: the `tests/gitrepo.py` helper. Only `test_poller.py` needs it, so it lives there.
