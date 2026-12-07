# Plan 026 — Release core 0.1.0

## Summary

Tasks 020–025 are merged into `develop`, so core can now ship its first release, `0.1.0`. Monitoring will pin it by git URL. The work:
- set the version;
- add a changelog;
- fix the README;
- keep `.development/` out of the sdist and the GitHub release archives (test first);
- merge `develop` → `main`, tag `v0.1.0`, create the GitHub release;
- bump `develop` to `0.2.0.dev0`.

The work is split in two:
- **Part A** (steps 1–6) lands on `develop` through a normal PR.
- **Part B** (steps 7–9) is the release itself. It changes `main` and publishes a tag and release, so I'll stop for your go-ahead between A and B.

## Steps

### Part A: branch `026-release-0-1-0` → PR into `develop`

1. **Packaging test first.** In `tests/test_packaging.py`, marked `integration`; skip if `uv` or `git` is missing:
   - `test_sdist_and_wheel_have_no_development_dir`: `uv build --out-dir tmp_path`. No member of the sdist (`tarfile`) or the wheel (`zipfile`) has `.development/` in its path. The wheel has `claudechestra/models.py`; the sdist has `src/claudechestra/` and `pyproject.toml`.
   - `test_git_archive_has_no_development_dir`: `git archive --worktree-attributes HEAD` piped into `tarfile`. No `.development/` entry; `src/claudechestra/models.py` is present.

   Run `make test-integration` and see both fail (the sdist currently holds about 46 `.development` files).
2. **Fix the packaging.**
   - `pyproject.toml`: `[tool.hatch.build.targets.sdist] exclude = [".development"]`.
   - `.gitattributes`: add `.development export-ignore`.

   Both tests now pass.
3. **Version.** `pyproject.toml` `version = "0.1.0"`, then `uv lock`. The existing `test_version_flag_prints_version` compares against `__version__` (taken from package metadata), so it needs no edit. I'll check that `claudechestra --version` prints `claudechestra 0.1.0` after `uv sync`.
4. **`CHANGELOG.md`** (new): `## 0.1.0 — <release date>`. A plain list of what core offers:
   - the poll cycle and orchestrator with the plan-hash approval gate;
   - git sync;
   - the markdown task store and KB;
   - the Claude planner;
   - the local runner (path jail, timeout, audit log);
   - the module loader;
   - config and Keychain secrets;
   - `doctor`, `run` and launchd;
   - monitoring hooks: the event log, `status.json`, the read-only task reader, holding uncommitted owner edits, and the `[monitoring]` config section.
5. **`README.md`**: a status line saying 0.1.0, and an install-from-tag snippet: `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.0"`.
6. **Verify and open the PR:** `make check` and `make test-integration`. PR into `develop`, then merge it.

### Part B: release (only after your go-ahead)

7. PR `develop` → `main` titled `Release 0.1.0`, body = the changelog section. Merge with a merge commit.
   - If CI is still stuck on runner capacity, I'll run `make check` locally on the merge result instead, as before.
8. On `main`, tag and release:
   - `git tag -a v0.1.0 -m "claudechestra-core 0.1.0"`, then `git push origin v0.1.0`;
   - `gh release create v0.1.0 --title "claudechestra-core 0.1.0"` with notes from the changelog section.
9. **Bump `develop`:** a small branch `026-bump-0-2-0-dev0` with `version = "0.2.0.dev0"` and `uv lock`, PR into `develop`, merge.

### Check (acceptance)

- Install from the tag in a scratch dir (`uv init`, then `uv add …@v0.1.0`). This import must work:
  `from claudechestra.models import DaemonStatus, Event, TaskEntry; from claudechestra.vault.store import MarkdownTaskReader`.
- Download the release's "Source code" tarball and list it: no `.development/`.
- Specs (`claudechestra-develop`, committed directly as before):
  - `specs/README.md`: the intro and the repo map row (core 0.1.0 released; Phase 1b core side done);
  - `specs/roadmap.md`: Phase 1b status.

## Files touched

| File | Change |
|---|---|
| `tests/test_packaging.py` | new, integration-marked |
| `pyproject.toml` | version, sdist exclude |
| `.gitattributes` | `.development export-ignore` |
| `uv.lock` | version |
| `CHANGELOG.md` | new |
| `README.md` | status line, install from tag |

## Risks and [Guess]es

- [Guess] The changelog date is the day of the `main` merge. If the PR into `develop` lands on an earlier day, I'll fix the date in the release PR.
- `uv build` in a test is slow (a few seconds). It is integration-marked, so `make check` stays fast.
- **Step 9 breaks the test suite as written.** The loader matches a core pre-release by its release version (`loader.py`), so `0.2.0.dev0` counts as `0.2.0`. The fixture modules `tests/fake_module` and `tests/fake_module_ops` (and the `tests/modules/conftest.py` default) require `core >=0.1,<0.2`, so on a `0.2.0.dev0` `develop` they would be rejected and the daemon and loader tests would fail. Options:
  - (a) Keep `0.2.0.dev0` and widen the fixture pins to `>=0.1,<0.3`. That is honest semver: a 0.2 core may break 0.1 modules, so real modules must opt in. **Recommended.**
  - (b) Bump to `0.1.1.dev0`. No fixture change, but the next release is then implied to be a patch, though it will carry Phase 2 features.

## Open questions for the reviewer

- Step 9: (a) `0.2.0.dev0` plus fixture pins `>=0.1,<0.3` (recommended), or (b) `0.1.1.dev0`?
- After Part A merges, OK to go ahead with Part B (merge into `main`, push tag `v0.1.0`, publish the GitHub release)?
