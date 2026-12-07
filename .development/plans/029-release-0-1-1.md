# Plan 029 — Release core 0.1.1

## Summary

Release `develop` (tasks 027 and 028 since `v0.1.0`) as core **0.1.1**:
- set the version;
- correct the built-in `notes` module's core range to `>=0.1,<0.2`;
- add a changelog section and update the README;
- merge `develop` → `main` and tag `v0.1.1`;
- continue `develop` as `0.1.2.dev0`.

No code changes beyond the version, the manifest range and the docs.

## Steps

### Release branch `029-release-0-1-1` (PR into `develop`)

1. **Plan commit:** this file.
2. **Red:** set `pyproject.toml` to `version = "0.1.1"` and run `uv lock`. Run `uv run pytest tests/notes/test_module.py`. Expected: `test_builtin_module_loads_enabled` fails because the module is invalid with `requires core >=0.2,<0.3, running 0.1.1`.
3. **Green:** set `src/claudechestra/notes/claudechestra.toml` to `core = ">=0.1,<0.2"`. Rerun the test, then `make test`.
4. **Docs:**
   - `CHANGELOG.md`: add `## 0.1.1 — 2026-12-08` above 0.1.0. It has a "Modules" item for the built-in `notes` module and `notes.write_note`, and a "Safety" item for the multi-call binaries and `grm`/`gmv`/`gdd` refusals.
   - `README.md`: the status line becomes `**Status: 0.1.1**`, and the install example becomes `@v0.1.1`.
5. **Verify:** run `make check`, `make test-integration` (which includes `tests/test_packaging.py`: no `.development/` in the sdist, wheel or archive) and coverage. Then `uv build` into the scratchpad and confirm the wheel has `claudechestra/notes/claudechestra.toml` and version `0.1.1`.
6. **Push and PR:** push the branch and open the PR into `develop`. **Stop:** you review and merge.

### Release (after the step 6 merge)

7. Open a PR `develop` → `main` titled `Release 0.1.1`, with the changelog section as the body. **Stop:** you merge it with a merge commit after CI.
8. Pull `main` and run `git tag -a v0.1.1 -m "claudechestra-core 0.1.1"` on the merge commit. Push the tag, then `gh release create v0.1.1 --title "claudechestra-core 0.1.1" --notes-file <changelog section>`.
9. **Check from the tag:** in a scratch dir, run `uv init`, then `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.1"`. `import claudechestra; from claudechestra.notes import module` prints `0.1.1`, and `claudechestra doctor --config <live028 config>` shows `module notes: 0.1.0 enabled`.
10. **Back on `develop`:** a branch `029-bump-0-1-2-dev0` sets `version = "0.1.2.dev0"` and runs `uv lock`. Run `make check` (the `notes` module still loads), then open a PR into `develop`. **Stop:** you merge it.

### Specs (`claudechestra-develop`, branch `029-release-0-1-1`, PR into `main`)

11. Update these files:
    - `specs/README.md`:
      - intro: core 0.1.1 released;
      - repo map row: 0.1.1 released, `develop` is `0.1.2.dev0`.
    - `specs/roadmap.md` (Phase 1b, Core side): 027 shipped in 0.1.1, not 0.1.0. The current line says "released as core 0.1.0", but 027 was merged after the `v0.1.0` tag. Also add a line for 0.1.1 with 027 and 028.
    - `specs/core.md` (Built-in module): add that the range is `>=0.1,<0.2` as of 0.1.1.

## Files touched

- `pyproject.toml`, `uv.lock`: version (`0.1.1`, then `0.1.2.dev0` in step 10).
- `src/claudechestra/notes/claudechestra.toml`: `core` range.
- `CHANGELOG.md`, `README.md`.
- Specs: `specs/README.md`, `specs/roadmap.md`, `specs/core.md` in `claudechestra-develop`.

No interfaces change.

## Tests first

- No new tests. The guard is the existing `tests/notes/test_module.py::test_builtin_module_loads_enabled`, which loads the real entry point with `claudechestra.__version__`. Step 2 runs it red, and step 3 makes it green.
- `tests/test_packaging.py` (marker `integration`) is run in step 5, since this is a release.
- Any version test stays as is: nothing hard-codes `0.2.0.dev0`. The `0.1.0` strings in `test_status.py`, `test_models.py` and `test_doctor.py` are fixtures, not the running version.

## Spec updates

As in step 11. They record releases and correct one wrong fact; no decision changes, beyond the `notes` range the task decided.

## Risks and [Guess]es

- [Guess] The changelog date is 2026-12-08, the day the tag is made. If the tag is made later, I'll use that date.
- [Guess] The `develop` → `main` merge and the version bump on `develop` each go through a PR you merge, as in 026. I push only branches and the tag; I never push to `main`.
- Risk: `main` has commits that `develop` lacks (the `ci-ubuntu-latest` PR #29 merged into `main`?). I'll check with `git log develop..origin/main` before opening the release PR. If `main` has its own commits, the release PR shows a conflict or extra diff, and I'll stop and ask.
- Risk: the 0.1.1 wheel is built from `main` after the merge, not from the release branch. The packaging test runs on the branch, and step 9 checks the tag itself.

## Open questions for the reviewer

- `develop` after the release: `0.1.2.dev0`, as proposed in the task. Confirm, or choose `0.2.0.dev0` with a wider `notes` range (`>=0.1,<0.3`).
- Monitoring's pin stays `@v0.1.0` (out of scope). Should I write a monitoring task to bump it afterwards?
