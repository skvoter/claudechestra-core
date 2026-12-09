# 034 — Tags on notes written by `notes.write_note`

## Context

The owner wants notes written by the built-in `notes` skill to carry Obsidian tags. The tags may come from the task ("write a note about X, tag it #reading") or be chosen by the planner.

Today `notes.write_note` (`src/claudechestra/notes/skills.py`, core task 028) takes only `title` and `body`. It writes `KB/notes/<title>.md` with the body exactly as given, never overwriting a note. Nothing puts tags on the note. The planner could write `#tag` text or a frontmatter block into `body`, but nothing tells it to, the format would vary from note to note, and nothing checks it.

Relevant code and specs:
- Skill and inputs: `src/claudechestra/notes/skills.py` (`WriteNoteInputs`, `WriteNote.run`). The planner builds step inputs from the pydantic schema, so the field descriptions are its instructions.
- Manifest: `src/claudechestra/notes/claudechestra.toml` (module `version = "0.1.0"`).
- Tests: `tests/notes/test_write_note.py` (real `MarkdownKnowledgeBase` in `tmp_path`, `ScopedKnowledgeBase`, no mocks).
- Spec: `../claudechestra-develop/specs/core.md`, "Built-in `notes` module" (the `notes.write_note` bullet).
- YAML: core already depends on `ruamel.yaml` (`vault/note.py`).

Obsidian reads tags from frontmatter as `tags:` with a YAML list. A tag may contain letters, digits, `_`, `-` and `/` for nesting (`project/claudechestra`). It may not contain spaces and may not be all digits. Obsidian treats tags case-insensitively.

## Reasoning

Options considered:
- **Inline `#tag` text appended to the body.** Visible in the note, but it mixes metadata into content and is harder to query or change later. Rejected.
- **Let the planner write frontmatter into `body`.** No code change, but there is no validation and the format would vary. Rejected.
- **A typed `tags` input written as YAML frontmatter.** The skill checks and normalizes the tags and writes one consistent block, which Obsidian's tag pane and search pick up. **Chosen.**

## Implementation

### Inputs

Add to `WriteNoteInputs`:

```python
tags: list[str] = Field(
    default_factory=list,
    max_length=10,
    description=(
        "Obsidian tags for the note, without '#'. Use the tags the task asks for; "
        "if it names none, add 1-3 short topical tags. Letters, digits, _ - and / "
        "(for nesting, e.g. project/claudechestra); no spaces."
    ),
)
```

Normalization runs in a `field_validator` before validation:
- Strip whitespace and any leading `#`.
- Turn inner whitespace runs into `-`.
- Lowercase.
- Drop duplicates, keeping the first occurrence.
- Drop tags that are empty after normalization.

After normalization, reject a tag that does not match `^[a-z0-9_\-/]+$`, that is all digits, or that starts or ends with `/`. The error names the bad tag.

### Output

When `tags` is non-empty, `run` writes a frontmatter block before the body:

```markdown
---
tags:
  - reading
  - project/claudechestra
---

<body>
```

When `tags` is empty, the output is the same as today: the body only, with no frontmatter.

If `body` already starts with a frontmatter block (`---` on its first line), the note would get two blocks. To prevent that, the step fails with a `ValueError` ("body has frontmatter; pass tags in `tags`") when `tags` is non-empty and the body starts with frontmatter. A body with frontmatter and no tags is written unchanged, as today. [Guess] see open question 2.

The YAML is produced by a small pure function, `render_frontmatter(tags: list[str]) -> str`, in `skills.py`. The tags are already restricted to safe characters, so plain string formatting is enough and `ruamel.yaml` is not needed. A test checks that the result parses back with `ruamel.yaml` to `{"tags": [...]}`.

`preview` is unchanged (same output path, no commands).

### Manifest and spec

- `claudechestra.toml`: module `version = "0.2.0"` (new optional input). The core range is unchanged.
- `specs/core.md`: update the `notes.write_note` bullet to describe `tags` and frontmatter. This is a companion PR into `claudechestra-develop` `main`, on branch `core-034-note-tags`.

### Tests to write first (`tests/notes/test_write_note.py`)

- With tags, the note starts with the frontmatter block, then a blank line, then the body. The frontmatter parses to `{"tags": ["a", "b"]}`.
- With no tags, the output is identical to today's: body plus `\n`, with no `---`.
- Normalization: `["#Reading", " deep work ", "reading"]` becomes `["reading", "deep-work"]`.
- Nesting kept: `"Project/Claudechestra"` becomes `"project/claudechestra"`.
- Rejected tags: `"123"`, `"a/"`, `"/a"`, `"a,b"`, `"a.b"`, and more than 10 tags. Each raises `ValidationError`.
- Empty-after-normalization tags (`"#"`, `"  "`) are dropped, not rejected.
- A body that starts with `---` plus non-empty tags fails the step with `ValueError` and writes nothing.
- A body that starts with `---` and has no tags is written unchanged.
- The schema exposes `tags` with its description: a test on `WriteNoteInputs.model_json_schema()`.
- The existing test that a note is never overwritten still passes with tags.
- `tests/notes/test_module.py`: the manifest version is `0.2.0`, if that test pins the version.

## Acceptance criteria

- `notes.write_note` accepts optional `tags` and writes them as a YAML `tags:` list in frontmatter. Obsidian shows the tags in its tag pane (live check on `claudechestra-vault-test`).
- Without tags, the behavior and output are unchanged.
- Invalid tags fail validation with a message that names the tag.
- The spec is updated in the companion PR.
- `make check` passes.

## Out of scope

- Editing tags on existing notes. The skill still never edits or overwrites a note.
- Other frontmatter fields (aliases, dates, source task link).
- A tag vocabulary or a lookup of tags already in the vault.

## Open questions

1. **Should the planner add tags on its own when the task names none?** Recommended: yes, 1-3 topical tags, as in the field description above. The alternative is to tag only when asked, which would change one sentence of the description.
2. **What should happen when the body already has frontmatter?** Recommended: fail the step when tags are given (above). The alternative is to merge `tags` into the existing block with `ruamel.yaml`. That is more code for a case the field description already steers the planner away from.
