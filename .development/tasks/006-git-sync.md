# 006 — Vault git sync

## Context

Phase 1, "git sync: pull with rebase, commit as `agent` only under `Agent/`, push, back off on conflict, never force-push". See `../specs/task-lifecycle.md` (Git sync) and `../specs/safety.md`.

## Reasoning

- Plain `git` via subprocess (decided stack), behind a `VaultSync` class with an injected command runner, so the safety rules are testable against real repos.
- Tests use a temp working repo plus a bare repo as its remote (CLAUDE.md: real resources where cheap). Git is a system tool, but it's required to develop anything here; skip only if `git` is missing.

## Implementation

### Files

```
src/claudechestra/vault/git.py
tests/vault/test_git.py
tests/conftest.py                # fixture: bare remote + two clones ("mac" and "phone")
```

### `VaultSync`

- `__init__(repo: Path, allowed_prefixes: tuple[str, ...] = ("Agent/",), author=("agent", "agent@claudechestra.local"))` [Guess] email.
- `pull() -> SyncResult`: `git pull --rebase`. On conflict: `git rebase --abort`, return `SyncResult(ok=False, error=...)`; never raise for expected git failures.
- `commit(paths: Sequence[str], message: str) -> bool`: refuses (raises `SyncSafetyError`) any path outside `allowed_prefixes`; stages exactly those paths (`git add -- <paths>`, including deletions/moves), commits with `-c user.name -c user.email`; returns False if nothing changed.
- `push() -> SyncResult`: plain `git push`. On rejection (remote moved): return not-ok; caller pulls next cycle. Never `--force` / `--force-with-lease`.
- `is_clean_rebase_state()` helper for startup: if a previous crash left a rebase in progress, abort it.
- All commands with a timeout (e.g. 60 s) and `GIT_TERMINAL_PROMPT=0` so it never hangs waiting for credentials.

### Tests to write first

- Pull brings in a note pushed from the "phone" clone.
- Commit of `Agent/Tasks/x.md` works; commit of `KB/notes.md` or `README.md` raises `SyncSafetyError`.
- Commit author is `agent`.
- Conflict: both clones edit the same line; `pull()` returns not-ok, leaves no rebase in progress, and the local commit is still there.
- Push rejected after the remote moves returns not-ok; a following pull+push succeeds.
- A grep-style test asserting the module source never contains `--force`.

## Acceptance criteria

- All of the above pass; `make check` passes; PR into `develop`.
- `safety.md` rules for git (only `Agent/`, never force-push, abort on conflict) each have a named test.

## Out of scope

- Deciding what to commit and when (poller, task 015). Logging conflicts to `Agent/Logs/` (the poller does it using `SyncResult`).

## Open questions

- `KnowledgeBase.write` (task 008) and Phase 2 KB seeds need commits under `KB/`. Keep `allowed_prefixes` configurable; the composition root decides (`Agent/` always, `KB/` only for explicit KB writes).
