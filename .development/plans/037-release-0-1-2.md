# Plan 037: Release core 0.1.2

## Summary

Release `develop` (tasks 030–036) as core **0.1.2**, a patch release decided by the owner. The `notes` range `>=0.1,<0.2` already accepts 0.1.2, so the release branch changes only the version, `uv.lock`, `CHANGELOG.md` and `README.md`. Then a `Release 0.1.2` PR into `main`, the `v0.1.2` tag and GitHub release, a `develop` bump to `0.1.3.dev0`, and a spec PR in `claudechestra-develop`.

## Steps

### Release branch `037-release-0-1-2` (this worktree)

1. Set `pyproject.toml` to `version = "0.1.2"`, then `uv lock`. Run `make test`; it must stay green. `tests/test_version.py` and `tests/notes/test_module.py` use the real package version, so they confirm the `notes` range accepts 0.1.2.
2. Add a `## 0.1.2 — 2026-12-09` section to `CHANGELOG.md`, above 0.1.1. It opens with one line, "Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading. Install from the git tag `v0.1.2`.", followed by:
   - **Tasks and the inbox** (032, 033)
   - **Planning** (030, 035 KB lookups)
   - **Knowledge base** (035 tags)
   - **Modules**: built-in `notes` 0.3.0 (034, 035)
   - **Operations** (031, 036)
   - **Upgrading**: the two new optional keys `log_level` and `namer_model`; monitoring needs core 0.1.2 to read day-folder task notes.

   Wording is in plain sentences, like the 0.1.1 section, with no task numbers in the text (the 0.1.x sections don't use them).
3. `README.md`:
   - Change `**Status: 0.1.1**` to `0.1.2`, and the install example to `@v0.1.2`.
   - Out-of-date items found: the config example doesn't show the two new keys. Add `# log_level = "INFO"  # DEBUG, INFO or WARNING` and `# namer_model = "claude-haiku-5-5"  # names new task notes` under `# enabled_modules`. In the Running section, the "Logs go to …" bullet gets "at `log_level`".
   - Nothing else in the README describes the notes skills or the task layout, so there is nothing more to fix.
4. Run `make check` and `make test-integration`. Then run `uv build` into a scratch `--out-dir` and list both artifacts: the wheel has `claudechestra/notes/claudechestra.toml`, and neither artifact has `.development/`.
5. Commit, push, and open a PR into `develop` ("037: prepare release 0.1.2"). **Stop for the owner's merge.**

### Release (after that PR is merged)

6. Open a PR `develop` → `main` titled `Release 0.1.2`, with the changelog section as the body. Once CI passes, **stop for the owner's merge** (merge commit).
7. On `main`, after the merge: `git tag -a v0.1.2 -m "claudechestra-core 0.1.2"`, then `git push origin v0.1.2`, then `gh release create v0.1.2 --title "0.1.2" --notes-file <changelog section>`.
8. Check the install: in a scratch dir, `uv init`, then `uv add "claudechestra-core @ git+…@v0.1.2"`. `__version__` must print `0.1.2`. Then `claudechestra doctor --config <scratch config on claudechestra-vault-test, notes enabled>` must show `module notes 0.3.0: enabled`.
9. Open a PR on branch `037-bump-0-1-3-dev0` from `develop` that sets `version = "0.1.3.dev0"` and runs `uv lock`, with `make check` green. **Stop for the owner's merge.**

### Specs (`claudechestra-develop`, branch `core-037-release-0-1-2` from `main`)

10. `specs/README.md`: update the status sentence and the core row ("0.1.2 released 2026-12-09 (tag `v0.1.2` on `main`) …; `develop` is `0.1.3.dev0`"). `specs/roadmap.md`: add a **Core 0.1.2** entry with the tag, the date, one line per task 030–036, and the monitoring pin as the open follow-up. `specs/core.md` is unchanged. Open the PR once the tag exists.

## Files touched

- `pyproject.toml`, `uv.lock`: version `0.1.2`, and later `0.1.3.dev0`.
- `CHANGELOG.md`: the 0.1.2 section.
- `README.md`: status, install tag, the two config keys, and the log level note.
- `claudechestra-develop/specs/README.md`, `specs/roadmap.md`.
- No source or test changes.

## Tests first

- No new tests. This release changes no behaviour. What guards it is already there: `test_version_matches_package_metadata` and `tests/notes/test_module.py` check that the built-in module loads with the real version, and the packaging test is in `make test-integration`. Step 1 runs them against `0.1.2` before anything else changes.

## Spec updates

- `specs/README.md` and `specs/roadmap.md`, as in step 10.

## Risks and [Guess]es

- [Guess] The changelog date is 2026-12-09, assuming the tag is pushed today. If it slips, the date is changed in the release branch before merging.
- `uv lock` may update other pinned dependencies if the lock is resolved fresh. If the lock diff touches more than the project version, run `uv lock` again with no upgrade flags. If unrelated changes remain, stop and report them; don't commit them.
- Monitoring stays pinned to `v0.1.1` until its own task, so it can't list day-folder tasks without the editable workaround. This is already out of scope in the task.

## Open questions

- None.
