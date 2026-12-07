# 008 — Markdown-folder KnowledgeBase

## Context

Phase 1 default `KnowledgeBase` over the vault's `KB/` folder: `search`, `read`, `write` (`../specs/core.md`). Skills get it through `SkillContext`; modules seed `KB/<module id>/` in Phase 2. The Obsidian module may replace it later, so stick to plain markdown.

## Reasoning

- Simple case-insensitive substring/term search over titles and bodies is enough for Phase 1 (KISS); smarter search is the Obsidian module's job.
- The vault outside `KB/` and `Agent/` is the owner's and read-only for the agent (`task-lifecycle.md`). Enforce it here.

## Implementation

### Files

```
src/claudechestra/vault/kb.py
tests/vault/test_kb.py
```

### `MarkdownKnowledgeBase(vault: Path)`

- `search(query, scope=None) -> list[NoteRef]`: `scope` is a sub-folder of `KB/` (e.g. `audio`). Ranks title matches first, then body matches; max 20 results [Guess].
- `read(path) -> str`: path relative to `KB/`; refuses anything resolving outside `KB/` (including symlinks).
- `write(path, text)`: new or existing file under `KB/`; records the path in `touched_paths()` for committing. Refuses paths outside `KB/`.
- No access to `Agent/` or the owner's other folders.

### Tests to write first

- Search finds by title and by body; `scope` limits to a sub-folder.
- `read("../Agent/Tasks/x.md")` and a symlink escaping `KB/` raise.
- `write` creates parent folders, is atomic, and reports the path.

## Acceptance criteria

- Implements `KnowledgeBase`; `make check` passes; PR into `develop`.

## Out of scope

- Seeding `KB/<module id>/` from modules (Phase 2). Committing KB writes (composition root, task 017; see task 006 open question).

## Open questions

- Should skills be allowed to write anywhere in `KB/`, or only under `KB/<their module id>/`? Recommend the latter (scope the `SkillContext` KB to the module's folder for writes, all of `KB/` for reads). Implement the scoping in task 010 if the owner agrees.
