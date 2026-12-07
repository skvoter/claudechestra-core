# 005 — Task note parsing and lossless editing

## Context

Phase 1, "markdown-folder task store: read and edit notes without reformatting them". This task covers the note format alone, as pure functions on text. The folder store that uses it is task 007.

Rules from `../specs/task-lifecycle.md`: the agent only changes `status`, `run_id`, `plan_sha` and the `## Plan` and `## Result` sections, and must preserve the rest of the file byte-for-byte where possible (`ruamel.yaml` round-trip). The owner's re-plan feedback is a comment line under `## Plan`.

## Reasoning

- Separating text handling from file and git I/O makes the trickiest part (lossless edits of hand-written notes, possibly from a phone editor) testable with plain strings.
- `ruamel.yaml` round-trip mode keeps comments, key order and quoting in frontmatter; `python-frontmatter` reformats, so use it at most for reading, or not at all. Prefer one library: ruamel for frontmatter, a small section splitter for the body.

## Implementation

### Files

```
src/claudechestra/vault/__init__.py
src/claudechestra/vault/note.py
tests/vault/test_note.py
tests/vault/fixtures/*.md        # realistic notes, incl. iPhone-edited ones
```

Add `ruamel.yaml` as a dependency.

### Functions

- `parse_note(task_id: str, text: str) -> Task`: frontmatter → fields; title from the first `# ` heading; body = text between the title and the first `## Plan`/`## Result` heading; `owner_comment` = any non-HTML-comment text under `## Plan` when `status: new` (re-plan feedback).
- `set_fields(text, *, status=None, run_id=None, plan_sha=None) -> str`: changes only those keys; everything else byte-identical.
- `replace_section(text, name: Literal["Plan","Result"], content) -> str`: replaces the section body, or appends the section if missing; other sections untouched.
- `read_section(text, name) -> str | None`.
- `NoteFormatError` for unrecoverable notes (no frontmatter, unparseable YAML).

Handle: CRLF line endings, missing trailing newline, empty `run_id:` values, extra owner-defined frontmatter keys, `## Plan` missing entirely, headings inside fenced code blocks (not sections).

### Tests to write first

- Round trip: `set_fields` on the spec example changes only the status line (assert a full-text diff of exactly one line).
- Owner keys, comments and key order survive.
- `replace_section` on a note with a following `## Result` keeps `## Result` intact.
- Re-plan comment is extracted; the agent's previous plan text is not mistaken for a comment (define how: the agent wraps its plan in markers, e.g. `<!-- plan:start -->`/`<!-- plan:end -->`, and only text outside them counts) [Guess].
- CRLF input stays CRLF.

## Acceptance criteria

- Pure functions, no file I/O, fully typed.
- Fixture notes include at least one with owner-added frontmatter keys and one with Windows/iOS line endings.
- `make check` passes; PR into `develop`.

## Out of scope

- Files, folders, moving notes (task 007). Plan rendering and hashing (task 012).

## Open questions

- Plan markers inside the note are a format addition; update `task-lifecycle.md` in this PR if adopted.
