# 026 — Release core 0.1.0

## Context

Phases 0 and 1 are done (`../claudechestra-develop/specs/roadmap.md`), and tasks 020–025 add the Phase 1b monitoring hooks. Nothing has been released: `pyproject.toml` says `0.1.0.dev0`, there are no tags, and `main` has nothing of Phase 1.

The owner decided (2026-12-07) that `claudechestra-monitoring` depends on core through a **git URL pinned to a tag**. So core needs a tag that contains the monitoring hooks. Branch rule (CLAUDE.md): a release is a merge `develop` → `main`; nothing is committed to `main` directly.

**Depends on 020–025 being merged into `develop`.** Do not start before.

## Reasoning

- The version is `0.1.0`: the first usable release. Per decisions.md, modules pin `core = ">=0.1,<0.2"`, which this satisfies.
- A short `CHANGELOG.md` gives monitoring and later modules one place to see what a core version offers. Keep it to a list of what exists (not per-task history).
- Tag on `main` after the merge, so the tag points at the release commit. Annotated tag `v0.1.0`.
- The README status line and `specs/README.md` ("Nothing has been implemented yet…") are out of date; fix both as part of the release.

## Implementation

### On a branch `026-release-0-1-0` from `develop`

1. `pyproject.toml`: `version = "0.1.0"`; `uv lock` so `uv.lock` matches.
2. `CHANGELOG.md`: `## 0.1.0 — <date>` with the Phase 1 and 1b features in plain words: the poll cycle and orchestrator with the plan-hash gate, git sync, markdown task store and KB, Claude planner, local runner with path jail, timeout and audit log, module loader, config and Keychain secrets, `doctor`, `run` and launchd, plus the event log, `status.json` and the read-only task reader for monitoring.
3. `README.md`: status says 0.1.0. Installing from a git tag: `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.0"`.
4. Test: `claudechestra --version` prints `0.1.0` (existing version test, update the expectation if it hard-codes the dev version).
5. `make check`, PR into `develop`, merge after review.

### Release

6. PR `develop` → `main` titled `Release 0.1.0`, body = the changelog section. Merge after CI passes. Use a merge commit, not a squash, so `main` keeps the history.
7. On `main`: `git tag -a v0.1.0 -m "claudechestra-core 0.1.0"`, `git push origin v0.1.0`, `gh release create v0.1.0 --notes-from-tag` (or the changelog section).
8. Back on `develop`: bump to `0.2.0.dev0` in a small follow-up commit through a PR, so `develop` builds are never mistaken for the release.

### Check

- In a scratch dir: `uv init`, `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.0"`, then `uv run python -c "from claudechestra.models import DaemonStatus, Event, TaskEntry; from claudechestra.vault.store import MarkdownTaskReader"` succeeds. This is what monitoring will do.

## Acceptance criteria

- Tag `v0.1.0` on `main`, GitHub release created, installable by git URL (check above).
- `develop` is at `0.2.0.dev0`.
- `specs/README.md` repo map and intro, and `specs/roadmap.md` Phase 1b status, are updated.

## Out of scope

- Publishing to PyPI.
- Changing repo visibility (see open question).

## Open questions

- **Visibility**: the specs say core is public, but `skvoter/claudechestra-core` is private on GitHub. While it stays private, installing by git URL needs GitHub credentials. That is fine on the owner's Mac (gh/git credential helper), but monitoring's CI needs a token or deploy key to fetch it. Making core public before the release removes that. The owner decides; the release itself works either way.
