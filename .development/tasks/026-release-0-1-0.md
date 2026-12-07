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
- **`.development/` stays out of everything that ships** (owner decision, 2026-12-08). It stays in git on `develop` and `main`: deleting it on `main` would cause a modify/delete conflict on every `develop` → `main` merge, and it would stay in history anyway. What ships is the wheel, the sdist and GitHub's release archives. Checked on 2026-12-08 with `uv build`: the wheel already contains only `claudechestra/`, but the sdist contains `.development/` (46 files), and GitHub's "Source code" archives contain the whole tagged tree. Fix both before tagging:
  - sdist: `[tool.hatch.build.targets.sdist] exclude = [".development"]`;
  - release archives: `.development export-ignore` in `.gitattributes` (which already holds `tests/vault/fixtures/*.md -text`).

## Implementation

### On a branch `026-release-0-1-0` from `develop`

1. `pyproject.toml`: `version = "0.1.0"`; `uv lock` so `uv.lock` matches.
2. `CHANGELOG.md`: `## 0.1.0 — <date>` with the Phase 1 and 1b features in plain words: the poll cycle and orchestrator with the plan-hash gate, git sync, markdown task store and KB, Claude planner, local runner with path jail, timeout and audit log, module loader, config and Keychain secrets, `doctor`, `run` and launchd, plus the event log, `status.json` and the read-only task reader for monitoring.
3. `README.md`: status says 0.1.0. Installing from a git tag: `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.0"`.
4. Keep `.development/` out of what ships (see Reasoning). Test first, in a new `tests/test_packaging.py` marked `integration` (it runs `uv build`, so it is slow and needs `uv`): build the sdist and wheel into `tmp_path`; assert no member path contains `.development/`, and the wheel still contains `claudechestra/models.py`. Check `.gitattributes` in the same test with `git archive --worktree-attributes HEAD` (no `.development/` entries); `--worktree-attributes` makes it see the change before it is committed. See it fail, then add the `pyproject.toml` and `.gitattributes` lines.
5. Test: `claudechestra --version` prints `0.1.0` (existing version test, update the expectation if it hard-codes the dev version).
6. `make check` and `make test-integration`, PR into `develop`, merge after review.

### Release

7. PR `develop` → `main` titled `Release 0.1.0`, body = the changelog section. Merge after CI passes. Use a merge commit, not a squash, so `main` keeps the history.
8. On `main`: `git tag -a v0.1.0 -m "claudechestra-core 0.1.0"`, `git push origin v0.1.0`, `gh release create v0.1.0 --notes-from-tag` (or the changelog section).
9. Back on `develop`: bump to `0.2.0.dev0` in a small follow-up commit through a PR, so `develop` builds are never mistaken for the release.

### Check

- In a scratch dir: `uv init`, `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.0"`, then `uv run python -c "from claudechestra.models import DaemonStatus, Event, TaskEntry; from claudechestra.vault.store import MarkdownTaskReader"` succeeds. This is what monitoring will do.

## Acceptance criteria

- Tag `v0.1.0` on `main`, GitHub release created, installable by git URL (check above).
- Neither the sdist nor the release's "Source code" archive contains `.development/` (download the archive from the GitHub release and list it). The wheel is unchanged.
- `develop` is at `0.2.0.dev0`.
- `specs/README.md` repo map and intro, and `specs/roadmap.md` Phase 1b status, are updated.

## Out of scope

- Publishing to PyPI.
- Changing repo visibility (already public since 2026-12-07).

## Open questions

None. Core was made public on 2026-12-07, so installing by git URL needs no credentials, in CI included.
