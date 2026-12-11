# 045: Release core 0.1.4

## Context

Core 0.1.3 is tagged (`v0.1.3`, 2026-12-11, task 042), and `develop` is at `0.1.4.dev0`. These changes are merged into `develop` since then:

- **043**: optional `CheckedSkill.check(inputs, ctx)`: a skill can refuse a step at planning (the refusal goes into the planner's single retry, then the planning failure the owner sees) and again before the run, with nothing created. `ctx` has the module's settings, a read-only KB and `exists(path)` limited to `allowed_inputs` (no `~` expansion). `CheckContext` and `CheckedSkill` are exported from `claudechestra` (PR #54, specs PR #24).
- **044**: per-skill `[[skills]] requires` and `network` in the manifest. A skill whose own tool is missing is *unavailable* while its module stays enabled. Declared hosts go into every plan step (`- **Network:** …`, covered by the plan hash), the runner refuses a step whose hosts differ from the skill's, and the run log records them. `doctor` and `module list` (and `--json`, `status.json`) name unavailable skills and network skills with their hosts. Hosts are declared and approved, not enforced (PR #55, specs PR #25).

Both are needed by `claudechestra-audio-mastering`: task 002 (`master_track` refusing bad inputs at planning) waits for 0.1.4, and task 009 (`download_track`) needs 044. Modules depend on core through a git tag, so the features reach them only with a release.

Same process as 029, 037 and 042: merge `develop` into `main` with a merge commit, then put an annotated tag on `main`. Nothing is committed to `main` directly.

## Reasoning

- **0.1.4, a patch release**, by the rule from 029/037/042 (`develop` is `0.1.4.dev0`, the next patch), and as tasks 043 and 044 planned ("ships as core 0.1.4"). Everything is additive:
  - `check` is optional; skills without it behave as before.
  - The new manifest keys are optional; manifests without them load as before.
  - `Step.network` defaults to `[]`, and an empty list is left out of the rendered plan and its hidden data, so **plans written by 0.1.3 and still waiting for approval keep their hash** and run after the upgrade.
  - `ModuleStatus` gains two fields with defaults; `module list --json` and `status.json` readers that ignore unknown keys are unaffected.
- **Visible behaviour changes** the changelog must name: the runner's refusal for an unknown skill now reads `unknown, disabled or unavailable skill`; `doctor` prints extra lines per skill (a warning for an unavailable skill does not change the exit code).
- **Module authors:** a module that uses `check` or the new keys must require `core = ">=0.1.4,<0.2"`. With an older core, the new keys make the module invalid (extra keys are forbidden, which is the right failure), but a `check` method would be silently ignored, so the version pin is what protects it. The changelog says so.
- **`develop` continues as `0.1.5.dev0`** after the release.

## Implementation

### On the release-prep branch `045-release-0-1-4` from `develop`

1. `version = "0.1.4"` in `pyproject.toml`, `uv lock`.
2. `CHANGELOG.md`: a `## 0.1.4 — <release date>` section in the style of 0.1.3, written for the owner and module authors:
   - Planning: steps a skill knows will fail are refused while planning, with the skill's reason.
   - Modules: skill-level `requires` (unavailable skills, `doctor` / `module list` lines) and `network` (the Network line in plans, runner check, run log).
   - For module authors: `CheckedSkill` / `CheckContext`, `exists` rules (absolute paths inside `allowed_inputs`, `~` not expanded), the new manifest keys and host rules, and the `>=0.1.4` pin.
   - Upgrading: no config changes; plans waiting for approval keep working; network hosts are not enforced yet.
3. `README.md`: status `0.1.4`, install example `@v0.1.4`.
4. `make check`, `make test-integration`, `uv build`: the wheel has `claudechestra/notes/claudechestra.toml` and `claudechestra/checks.py`; neither artifact has `.development/`.
5. PR into `develop`, merge.

### Release

6. PR `develop` → `main` titled `Release 0.1.4`, the changelog section as body; CI green; merge with a merge commit.
7. On `main`: `git tag -a v0.1.4 -m "claudechestra-core 0.1.4"`, push the tag, create the GitHub release `v0.1.4` with the changelog section as notes.
8. On `develop`: bump to `0.1.5.dev0` (`uv lock`) in a small PR.

### Specs (`claudechestra-develop`)

- `specs/README.md` and `specs/roadmap.md`: core 0.1.4 released (tag, date, tasks 043–044); `develop` is `0.1.5.dev0`. Note that audio-mastering tasks 002 and 009 are unblocked on the core side.

## Acceptance criteria

- Tag `v0.1.4` is on `main` and the GitHub release exists.
- `make check` and `make test-integration` pass on the release branch; the build check above holds; CI is green on the `develop` → `main` PR.
- A plan rendered by 0.1.3 (no `network` key) parses and keeps its `plan_sha` under 0.1.4 (covered by `test_a_plan_without_hosts_renders_as_before_044`; re-run, not re-written).
- `develop` is at `0.1.5.dev0`.

## Out of scope

- Code changes other than version, changelog and README.
- Bumping the core pin in `claudechestra-audio-mastering` or `claudechestra-monitoring` (their own tasks); PyPI; restarting the owner's daemon.
- Deleting the merged feature branches `043-skill-check-at-planning` and `044-skill-network-and-requirements` (the agent environment can't delete branches; the owner does it on GitHub).

## Decisions

- Patch release 0.1.4, as tasks 043 and 044 planned (owner asked for the 0.1.4 release task, 2026-12-11).

## Open questions

- Release date in the changelog: the day the release PR merges (expected 2026-12-11).
