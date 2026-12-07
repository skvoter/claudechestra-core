# 029 — Release core 0.1.1

## Context

Core 0.1.0 is tagged (`v0.1.0`, 2026-12-07) and `develop` is at `0.2.0.dev0` (task 026 step 9). Since then, `develop` has two merged changes:
- **027**: the command helper also refuses multi-call binaries (`coreutils`, `busybox`, `toybox`) and GNU `grm`/`gmv`/`gdd` (PR #31).
- **028**: the built-in `notes` module with the skill `notes.write_note`. It is opt-in and writes new notes to `KB/notes/` (PR #32). It was live-checked against `claudechestra-vault-test`.

The owner asked for release **0.1.1** (2026-12-08).

The release process is the one from task 026, minus the one-time parts (packaging exclusions, `.gitattributes`, the packaging test, and the README install section, which all exist now). A release is a merge `develop` → `main` with a merge commit, then an annotated tag on `main`. Nothing is committed to `main` directly.

**Version conflict to resolve in this task.** `src/claudechestra/notes/claudechestra.toml` says `core = ">=0.2,<0.3"`, which was written against `0.2.0.dev0`. Released as `0.1.1`, the core would report its own built-in module **invalid** ("requires core >=0.2,<0.3, running 0.1.1"). `tests/notes/test_module.py::test_builtin_module_loads_enabled` loads the module with the real `__version__`, so it fails as soon as the version changes. That test is the guard working as intended.

## Reasoning

- **0.1.1 rather than 0.2.0.** Both changes are backward-compatible: a stricter denylist, and a new opt-in module that changes nothing for configs that don't enable it. No interface, model or config key changed. Modules pin core ranges like `>=0.1,<0.2` (decisions.md, module-contract.md), so a 0.2.0 would make every existing module invalid for no reason. 0.1.1 keeps them loading.
- **The `notes` range becomes `>=0.1,<0.2`.** The rule "bumped with the core's minor version" (core.md, Built-in module) still holds. This only corrects a range that was set ahead of the real release line.
- **`develop` continues as `0.1.2.dev0`, not back to `0.2.0.dev0`.** `0.2.0.dev0` would fail the `notes` range again. The minor bump to 0.2 happens when a change actually breaks compatibility, together with the `notes` range. That bump is a decision for that future task.
- The changelog gets a `0.1.1` section in plain words, like `0.1.0`.

## Implementation

### On a branch `029-release-0-1-1` from `develop`

Tests first:
1. Change `pyproject.toml` to `version = "0.1.1"` and run `uv lock`.
2. Run `make test` and confirm that `test_builtin_module_loads_enabled` fails with `requires core >=0.2,<0.3, running 0.1.1`. That's the right reason.
3. Change `src/claudechestra/notes/claudechestra.toml` to `core = ">=0.1,<0.2"`. Then `make test` is green.
4. `CHANGELOG.md`: add `## 0.1.1 — <date>` above 0.1.0, with these items:
   - **Built-in `notes` module:** the skill `notes.write_note` creates a new note at `KB/notes/<title>.md`. It never overwrites an existing note, and it is opt-in through `enabled_modules`. It lets the full flow be checked live without installing a module.
   - **Safety:** the command helper also refuses multi-call binaries (`coreutils`, `busybox`, `toybox`) and GNU `grm`, `gmv`, `gdd`.
5. `README.md`: update the install example tag from `@v0.1.0` to `@v0.1.1`, and the status line if it names the version.
6. Run `make check` and `make test-integration` (the packaging test). Open a PR into `develop` and merge after review.

### Release

7. Open a PR `develop` → `main` titled `Release 0.1.1`, with the changelog section as the body. Merge it after CI passes, using a merge commit.
8. On `main`, run `git tag -a v0.1.1 -m "claudechestra-core 0.1.1"`, then `git push origin v0.1.1`, then `gh release create v0.1.1` with the changelog section as notes.
9. Back on `develop`, bump to `0.1.2.dev0` (`uv lock`) in a small PR. The `notes` range `>=0.1,<0.2` still accepts it.

### Specs (`claudechestra-develop`)

- `specs/roadmap.md`: record core 0.1.1 released and `develop` at `0.1.2.dev0`.
- `specs/core.md`, Built-in module [Guess]: the range is now `>=0.1,<0.2`. Fix the wording if it implies 0.2.

### Check

- In a scratch dir, run `uv init`, then `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.1"`.
- Then `uv run python -c "import claudechestra; from claudechestra.notes import module; print(claudechestra.__version__)"` prints `0.1.1`.
- Run `claudechestra doctor` with the live-check config (`enabled_modules = ["notes"]`) against the installed tag. It shows `module notes: 0.1.0 enabled`.

## Acceptance criteria

- Tag `v0.1.1` is on `main`, the GitHub release exists, and the tag is installable by git URL (check above).
- The wheel and sdist contain no `.development/` (the existing packaging test passes), and the wheel contains `claudechestra/notes/claudechestra.toml`.
- `make check` passes on the release branch. `test_builtin_module_loads_enabled` passes with version `0.1.1`.
- `develop` is at `0.1.2.dev0`, and the `notes` module still loads enabled there.
- The specs are updated as listed.

## Out of scope

- PyPI.
- Bumping `claudechestra-monitoring`'s pin from `@v0.1.0` to `@v0.1.1`. It's a separate change in that repo, if wanted. Monitoring uses only `models` and `vault.store`, which didn't change.
- Any code change other than the version, the `notes` range, the changelog and the README.

## Open questions

- Should `develop` be `0.1.2.dev0` after the release (proposed), or go back to `0.2.0.dev0`, which would need the `notes` range widened to `>=0.1,<0.3`?
