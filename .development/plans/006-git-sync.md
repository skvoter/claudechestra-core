# Plan 006 — Vault git sync

## Summary

Add `VaultSync`, a small adapter over plain `git` (subprocess) that pulls with rebase, commits as `agent` only paths under the allowed prefixes (`Agent/` by default), pushes, and backs off on conflict or rejection. It never force-pushes. Expected git failures come back as a `SyncResult`, not as exceptions. The git command runner is injected; the default runner sets a timeout and `GIT_TERMINAL_PROMPT=0`. Tests run against real repos: a bare remote and two clones, "mac" and "phone".

Work happens in a separate worktree branched from `origin/develop` (001–002 merged), so the uncommitted 004/005 work in the main checkout is left alone.

## Steps

1. **Fixture**: `tests/gitrepo.py` (a `git(repo, *args)` helper) and `tests/conftest.py` (`vaults` fixture: bare remote, then `mac` and `phone` clones, with an initial commit containing `README.md`, `KB/notes.md` and `Agent/Tasks/.gitkeep`). The fixture isolates git from the user's config (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1` via `monkeypatch`) so that global signing, hooks or `pull.rebase` settings can't change results. It uses `init -b main`. A module-level `pytestmark = skipif(shutil.which("git") is None)` sits in the git test module.
2. **`run_git` runner, tests first**: env and timeout tests, then the implementation.
3. **`commit` path guard, tests first**: allowed, refused and traversal cases, then the implementation.
4. **`commit` behaviour, tests first**: author, deletions, nothing-changed, unrelated staged/dirty files not swept in.
5. **`pull`, tests first**: brings in phone note; conflict → aborted, not-ok, local commit kept; dirty owner files don't block it.
6. **`push`, tests first**: rejected after remote moved → not-ok; pull + push then succeeds.
7. **Stale rebase recovery, tests first**: simulate a crash mid-rebase, then recover.
8. **Timeout / no-force tests**: fake runner raising `TimeoutExpired`; grep test on module source.
9. Spec update (see below), `make check`, coverage, commits, push, PR into `develop`.

## Files touched

New:
- `src/claudechestra/vault/__init__.py` (empty; task 005 adds the same empty file, so the merge is trivial)
- `src/claudechestra/vault/git.py`
  - `GitRun = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]`: the injected runner seam
  - `run_git(repo: Path, args: Sequence[str], *, timeout_s: float = 60) -> CompletedProcess[str]`: `git -C repo ...`, `capture_output`, `text`, `check=False`, `env = os.environ | {"GIT_TERMINAL_PROMPT": "0"}`; raises `subprocess.TimeoutExpired`
  - `@dataclass(frozen=True) SyncResult`: `ok: bool`, `conflict: bool = False`, `error: str | None = None`. `conflict` lets the poller choose `EventKind.SYNC_CONFLICT` vs `SYNC_ERROR` (both already in `models.py`)
  - `class SyncSafetyError(Exception)`, `class GitError(Exception)` (unexpected failures in `commit`, e.g. a path git doesn't know)
  - `class VaultSync`:
    - `__init__(repo: Path, allowed_prefixes: tuple[str, ...] = ("Agent/",), author: tuple[str, str] = ("agent", "agent@claudechestra.local"), run: GitRun | None = None)`. With no `run` given, it uses `partial(run_git, repo)`
    - `pull() -> SyncResult`: `git pull --rebase --autostash`. On failure: if a rebase is in progress, `git rebase --abort` and return `conflict=True`; otherwise return `ok=False` with the stderr tail. On `TimeoutExpired`: abort any rebase and return `ok=False, error="timeout"`
    - `commit(paths: Sequence[str], message: str) -> bool`: validates every path first (see below), raising `SyncSafetyError` before any git call. Then it runs `git add -A -- <paths>` (stages edits, new files and deletions; a move is passed as both old and new paths). If `git diff --cached --quiet -- <paths>` shows nothing, it returns `False`. Otherwise it runs `git -c user.name=… -c user.email=… commit -m <message> -- <paths>`; the pathspec form (`--only`) commits just those paths even if something else is staged. A non-zero exit raises `GitError`
    - `push() -> SyncResult`: plain `git push`. On non-zero exit it returns `ok=False`; on timeout, `ok=False, error="timeout"`
    - `abort_stale_rebase() -> bool`: if `.git/rebase-merge` or `.git/rebase-apply` exists (located via `git rev-parse --git-path`), it runs `git rebase --abort` and returns `True`
  - Path validation (`_check_path`): the path must be relative POSIX with no `..` segment, no leading `/`, and not empty. It must start with one of `allowed_prefixes`. `Agent/../KB/x.md`, `/abs/Agent/x`, `Agentfoo/x` and `KB/notes.md` are all refused
- `tests/gitrepo.py`, `tests/conftest.py`, `tests/vault/__init__.py`, `tests/vault/test_git.py`

Changed: `specs/task-lifecycle.md` (one line, see below). No new dependencies.

## Tests first (`tests/vault/test_git.py`)

Real repos throughout. The only fake is a runner that raises `TimeoutExpired`, which is the boundary.

Runner:
- `test_run_git_disables_terminal_prompt`: `run_git(repo, ["-c", "alias.e=!env", "e"])` output contains `GIT_TERMINAL_PROMPT=0`.
- `test_run_git_times_out`: `run_git(repo, ["-c", "alias.s=!sleep 5", "s"], timeout_s=0.2)` raises `TimeoutExpired`.

Safety (`safety.md`: only `Agent/`):
- `test_commit_under_agent_succeeds`: write `Agent/Tasks/x.md`, `commit(...)` returns True, and `git log -1 --name-only` lists it.
- `test_commit_outside_agent_refused` (parametrised over `KB/notes.md`, `README.md`, `Agent/../KB/notes.md`, `/Agent/x.md`, `Agentx/y.md`, `""`): raises `SyncSafetyError`, and HEAD is unchanged.
- `test_commit_mixed_paths_refused_entirely`: `["Agent/Tasks/x.md", "KB/notes.md"]` raises, and nothing is committed or staged.
- `test_kb_prefix_allowed_when_configured`: `allowed_prefixes=("Agent/", "KB/")` commits `KB/notes.md`.
- `test_commit_author_is_agent`: `%an <%ae>` and `%cn` are both `agent`.
- `test_commit_does_not_sweep_in_other_changes`: owner's modified `README.md` (staged and unstaged) stays uncommitted after an `Agent/` commit.
- `test_commit_deletion`: delete a tracked `Agent/` file and commit; it is gone from HEAD.
- `test_commit_nothing_changed_returns_false`.

Pull/push:
- `test_pull_brings_in_phone_note`.
- `test_pull_with_dirty_owner_file_succeeds`: autostash; the owner's edit is still in the working tree after the pull.
- `test_pull_conflict_aborts` (`safety.md`: abort on conflict): both edit the same line; result `ok=False, conflict=True`; no rebase in progress; the local commit is still HEAD and the file holds the mac version.
- `test_push_rejected_then_recovers`: phone pushes, so the mac push returns `ok=False`; then `pull()` and `push()` are both ok, and the remote has both commits.
- `test_pull_timeout_returns_not_ok`: fake runner raising `TimeoutExpired` gives `ok=False, error="timeout"`, no raise.
- `test_push_failure_without_remote`: no `origin` gives `ok=False` with error text, no raise.

Recovery:
- `test_abort_stale_rebase`: create a conflict with raw `git pull --rebase` (simulates a crash mid-rebase); `abort_stale_rebase()` returns True, no rebase is left, and a second call returns False.

`safety.md`: never force-push:
- `test_module_never_force_pushes`: the source of `claudechestra/vault/git.py` contains neither `--force` nor `force`, and no `+` refspec in a push call.

## Spec updates

Specs live in the workspace (`claudechestra/specs/`, outside this repo), so this edit is made there, not in the PR:

- `specs/task-lifecycle.md` Git sync: "pull uses `--rebase --autostash` so the owner's uncommitted Mac edits don't block the sync" (if you accept the autostash `[Guess]` below).

## Risks and [Guess]es

- [Guess] Author email `agent@claudechestra.local` (from the task).
- [Guess] `git pull --rebase --autostash`. The task says plain `--rebase`, but the owner edits the Mac clone in Obsidian, so uncommitted changes outside `Agent/` will often be present and a plain `--rebase` would then refuse to pull at all. If the autostash re-apply conflicts, git keeps the owner's changes in the stash and reports it; we return `ok=True` with the pull done, so the owner's work is never lost or committed by us.
- [Guess] The git tests are **not** behind the `integration` marker. They use `skipif(no git)`, as the task's Reasoning says (git is required to develop at all). CLAUDE.md's "system tool behind a marker" rule is otherwise followed.
- [Guess] `SyncResult` gets a `conflict` flag (not in the task) so the poller can tell `SYNC_CONFLICT` from `SYNC_ERROR`.
- [Guess] `GitError` is raised by `commit` on unexpected git failures (e.g. a pathspec git doesn't know). "Never raise for expected git failures" is read as applying to pull/push network and conflict cases.
- Rename: the task's `is_clean_rebase_state()` reads as a pure query, but it aborts a rebase. I propose `abort_stale_rebase() -> bool`.
- Risk: the committer identity could still be overridden by `GIT_COMMITTER_*` env vars in the daemon's environment. This is acceptable: we control the launchd env.

## Open questions

1. OK with `--autostash` on pull (and the matching spec line)?
2. OK with the `is_clean_rebase_state` → `abort_stale_rebase` rename?
