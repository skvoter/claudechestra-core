# 037: Release core 0.1.2

## Context

Core 0.1.1 is tagged (`v0.1.1`, 2026-12-08, task 029), and `develop` is at `0.1.2.dev0`. These changes are merged into `develop` since then:

- **030**: the planner fills in a summary from the steps when the model gives none (PR #36).
- **031**: per-cycle logging. The summary line shows the cycle number and duration. Pulls, tasks found, archives and commits are logged at INFO, and a full trace at DEBUG. New config key `log_level` (PR #37).
- **032**: plain notes (no frontmatter) dropped in `Agent/Inbox/` become tasks. The agent adds `status: new` and `created` on pickup (PR #38).
- **033**: task notes go in day folders, `Agent/Tasks/YYYY-MM-DD/NNNN-YYYYMMDD-HHMM-<slug>.md`. A small Claude model writes the slug (new config key `namer_model`). Core always cleans the slug and falls back to the title. Archive keeps the day folder, and old flat notes still work (PR #39).
- **034**: `notes.write_note` takes tags (PR #40).
- **035**: tags in the KB (`KnowledgeBase.search(query, scope, tags)`, `NoteRef.tags`). A read-only `KnowledgeReader` lets the planner look up the KB while planning (`kb_search`, `kb_read`, at most 8 lookups). New skills `notes.find_notes` (read) and `notes.edit_note` (write, `KB/notes/` only, all-or-nothing). The `notes` module is now 0.3.0 (PR #41).
- **036**: the SIGTERM/SIGINT handler is signal-safe. A stop no longer logs a `Logging error` and can no longer hang (PR #42).

The owner asked for release **0.1.2** (2026-12-09).

Use the same release process as 029: merge `develop` into `main` with a merge commit, then put an annotated tag on `main`. Nothing is committed to `main` directly.

**Version range.**
- `src/claudechestra/notes/claudechestra.toml` says `core = ">=0.1,<0.2"`, and 0.1.2 is inside it.
- So the manifest does not change, and `tests/notes/test_module.py::test_builtin_module_loads_enabled` stays green with the new version.
- No other module exists yet.

**Monitoring.**
- `claudechestra-monitoring` pins core `@v0.1.1`. That reader doesn't know the day folders from 033, so it can't list the tasks the new daemon writes.
- During live checks it was run with `--with-editable ../claudechestra-core` to get around this.
- Once the tag exists, monitoring needs its pin moved to `@v0.1.2`. That belongs to a monitoring task, not this one.

## Reasoning

- **0.1.2, as the owner decided.**
  - Nothing an existing config, vault or module relies on is removed. Old flat task notes still work, and both new config keys are optional with defaults.
  - `KnowledgeBase.search` gains a parameter with a default, so modules that call it are unaffected.
  - A patch release keeps any module pinned to `>=0.1,<0.2` loading. That includes the built-in `notes`.
  - The one thing an older reader can't handle is the day-folder layout (033). The changelog's "Upgrading" note says so: monitoring needs core 0.1.2.
- **`develop` continues as `0.1.3.dev0`** after the release. That is the rule the owner chose in 029: the next patch with `.dev0`. It stays inside `>=0.1,<0.2`.
- **The changelog gets a `0.1.2` section in plain words**, like the earlier ones.

## Implementation

### On a branch `037-release-0-1-2` from `develop`

1. Set `version = "0.1.2"` in `pyproject.toml` and run `uv lock`. Run `make test`; it must stay green, including `tests/notes/test_module.py` with the real `__version__`. No new test is needed: the existing module test is what checks that the range accepts the release.
2. `CHANGELOG.md`: add `## 0.1.2 — <date>` above 0.1.1, grouped like the earlier sections:
   - **Tasks and the inbox:**
     - Plain inbox notes become tasks (032).
     - Day folders and `NNNN-YYYYMMDD-HHMM-<slug>.md` names. The slug comes from a small Claude model (`namer_model`), is cleaned by core, and falls back to the title. Archive keeps the day folder, and old flat notes still work (033).
   - **Planning:**
     - A fallback summary when the model gives none (030).
     - Read-only KB lookups while planning, so plans can name exact notes and text (035).
   - **Knowledge base:** tags from frontmatter and inline `#tags`, a tag filter in `search`, and `NoteRef.tags` (035).
   - **Built-in `notes` module 0.3.0:**
     - Tags in `write_note` (034).
     - `find_notes`, plus `edit_note`, which edits only `KB/notes/` and applies all edits or none (035).
   - **Operations:** per-cycle logging and `log_level` (031); a signal-safe stop with no `Logging error` and no possible hang (036).
   - **Upgrading:**
     - Backward-compatible: modules pinned to `>=0.1,<0.2` keep loading.
     - Two new optional config keys: `log_level` and `namer_model`.
     - `claudechestra-monitoring` needs core 0.1.2 to read day-folder task notes.
3. `README.md`:
   - Status `0.1.2`, install example `@v0.1.2`.
   - Fix anything in the README that describes features now out of date, such as a list of `notes` skills.
4. Run `make check` and `make test-integration` (the packaging test).
5. Run `uv build`. The wheel must contain `claudechestra/notes/claudechestra.toml`, and neither artifact may contain `.development/`.
6. Open a PR into `develop`, and merge it after review.

### Release

7. Open a PR `develop` → `main` titled `Release 0.1.2`, with the changelog section as the body. Merge it after CI passes, with a merge commit.
8. On `main`:
   - `git tag -a v0.1.2 -m "claudechestra-core 0.1.2"`
   - `git push origin v0.1.2`
   - `gh release create v0.1.2`, with the changelog section as notes.
9. Back on `develop`, bump to `0.1.3.dev0` (`uv lock`) in a small PR.

### Specs (`claudechestra-develop`, branch `core-037-release-0-1-2`, merged once the tag exists)

- `specs/README.md`: in the repo table row and the status sentence, say core 0.1.2 is released and `develop` is at `0.1.3.dev0`.
- `specs/roadmap.md`: add a **Core 0.1.2** entry:
  - The tag and the date.
  - Tasks 030–036, one line each.
  - The monitoring pin as the open follow-up.
- `specs/core.md`: the Built-in module range stays `>=0.1,<0.2` (no change).

### Check

- In a scratch dir:
  - `uv init`
  - `uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.2"`
  - `uv run python -c "import claudechestra; print(claudechestra.__version__)"` prints `0.1.2`.
- Run `claudechestra doctor` from the installed tag with the test config (`claudechestra-vault-test`, `enabled_modules = ["notes"]`). It shows `module notes 0.3.0: enabled`.

## Acceptance criteria

- Tag `v0.1.2` is on `main`, the GitHub release exists, and the tag installs by git URL (check above).
- The wheel contains the `notes` manifest, and neither the wheel nor the sdist contains `.development/`.
- `make check` and `make test-integration` pass on the release branch.
- `develop` is at `0.1.3.dev0`, and `notes` still loads enabled there.
- The specs are updated as listed.

## Out of scope

- Moving `claudechestra-monitoring`'s pin to `@v0.1.2` and releasing monitoring. Do it right after, as a monitoring task. Monitoring needs it to show day-folder tasks without the editable workaround.
- PyPI.
- Any code change other than the version, the changelog and the README.
- Restarting the owner's services on the tagged release.

## Decisions

- Patch release 0.1.2, not 0.2.0 (owner, 2026-12-09). The `notes` range stays `>=0.1,<0.2`.
- `develop` after the release is `0.1.3.dev0`, by the rule chosen in 029.

## Open questions

- None. The changelog date is the release day: [Guess] 2026-12-09.
