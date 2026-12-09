# Plan 034 — Tags on notes written by `notes.write_note`

## Summary

Add an optional `tags` input to `notes.write_note`. Tags are normalized and validated, then written as a YAML `tags:` list in frontmatter. Without tags, the output is unchanged. Both open questions take the task's recommendations: the planner adds 1-3 tags when the task names none, and a body that already has frontmatter fails the step when tags are given. The owner approved implementing straight through to merge on 2026-12-09.

## Steps

1. Tests for the `tags` input: normalization, rejection, dropping empty tags, and the schema description. Then add `WriteNoteInputs.tags` with a `field_validator`.
2. Tests for `render_frontmatter` and the `run` output (with and without tags, frontmatter clash, no overwrite with tags). Then implement `render_frontmatter` and the `run` change.
3. Bump the manifest version to 0.2.0.
4. Update the `notes.write_note` bullet in `specs/core.md` (companion PR into `main`).
5. `make check`, coverage, PRs.

## Files touched

- `src/claudechestra/notes/skills.py`:
  - `TAG` regex.
  - `WriteNoteInputs.tags` and its `_normalize_tags` validator.
  - `render_frontmatter(tags) -> str`.
  - `WriteNote.run` writes the frontmatter and refuses a body that already has frontmatter when tags are given.
- `src/claudechestra/notes/claudechestra.toml`: version `0.2.0`.
- `tests/notes/test_write_note.py`: new tests. They use the existing real-KB `Env`, with no mocks.
- `claudechestra-develop/specs/core.md`.

## Risks and [Guess]es

- [Guess] At most 10 tags. Tags are lowercased, and spaces become `-`.
- [Guess] A body with frontmatter plus tags fails the step instead of merging the tags.
- [Guess] A tag must not contain `//` (an empty nesting level).
