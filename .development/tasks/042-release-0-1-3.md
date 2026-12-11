# 042: Release core 0.1.3

## Context

Core 0.1.2 is tagged (`v0.1.2`, 2026-12-09, task 037), and `develop` is at `0.1.3.dev0`. These changes are merged into `develop` since then:

- **038**: tag management in the `notes` module: `notes.list_tags`, `notes.find_untagged`, `notes.rename_tag`; `KnowledgeReader.list_notes`. Module 0.4.0 (PR #46).
- **039**: `claudechestra module add` (`github:` and `path:` sources) and `claudechestra module list`; modules' `kb_seed/` starter notes are seeded into `KB/<id>/` once by the daemon, with a `module_seeded` event (PR #47).
- **040**: `notes.write_note` takes an optional `folder`, a subfolder of `KB/notes/` created if missing. Module 0.5.0 (PR #48).
- **041**: `claudechestra service install` / `service uninstall` generate and install the launchd agent; the plist template is gone (PR #49).

The owner asked for a release to `main` (2026-12-11). Same process as 029 and 037: merge `develop` into `main` with a merge commit, then put an annotated tag on `main`. Nothing is committed to `main` directly.

## Reasoning

- **0.1.3, a patch release**, by the rule from 029 and 037 (`develop` is `0.1.3.dev0`, the next patch). Everything is additive: new CLI commands, new skills, a new optional `write_note` input, seeding only for modules that ship `kb_seed/`. The `notes` manifest keeps `core = ">=0.1,<0.2"`, so modules pinned to that range keep loading.
- The one visible removal is the plist template `deploy/com.claudechestra.core.plist`; an agent installed from it keeps working and is replaced by the next `service install`. The changelog says so.
- **`develop` continues as `0.1.4.dev0`** after the release.

## Implementation

### On the release-prep branch from `develop`

1. `version = "0.1.3"` in `pyproject.toml`, `uv lock`.
2. `CHANGELOG.md`: turn `Unreleased` into `## 0.1.3 — 2026-12-11`, adding 038–040 next to the 041 entries, plus an "Upgrading" section.
3. `README.md`: status `0.1.3`, install example `@v0.1.3`, the CLI sentence lists `module` and `service`.
4. `make check`, `make test-integration`, `uv build`: the wheel has `claudechestra/notes/claudechestra.toml`; neither artifact has `.development/`.
5. PR into `develop`, merge.

### Release

6. PR `develop` → `main` titled `Release 0.1.3`, the changelog section as body; merge with a merge commit.
7. On `main`: `git tag -a v0.1.3 -m "claudechestra-core 0.1.3"`, push the tag, `gh release create v0.1.3` with the changelog section as notes.
8. On `develop`: bump to `0.1.4.dev0` (`uv lock`) in a small PR.

### Specs (`claudechestra-develop`)

- `specs/README.md` and `specs/roadmap.md`: core 0.1.3 released (tag, date, tasks 038–041); `develop` is `0.1.4.dev0`.

## Acceptance criteria

- Tag `v0.1.3` is on `main` and the GitHub release exists.
- `make check` and `make test-integration` pass on the release branch; the build check above holds.
- `develop` is at `0.1.4.dev0`.

## Out of scope

- Code changes other than version, changelog and README.
- Moving monitoring's core pin; PyPI; restarting the owner's services.

## Decisions

- [Guess] Patch release 0.1.3, not 0.2.0, following the rule from 029/037; the owner asked for "a release" without naming a version.
