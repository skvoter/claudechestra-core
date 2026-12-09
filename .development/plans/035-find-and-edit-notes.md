# Plan 035 — Find notes and edit an existing note

## Summary

Three parts:
1. KB search can filter by tags. The tags come from frontmatter and from inline `#tag` words.
2. The planner gets read-only KB tools (`kb_search`, `kb_read`) during planning, so an edit step names an exact file and exact text before the owner approves.
3. The `notes` module gets `notes.find_notes` (risk `read`) and `notes.edit_note` (risk `write`). The second does exact replace, append, and add or remove tags, on notes under `KB/notes/` only.

Open questions 1 and 2 follow the task's recommendations: edits stay in `KB/notes/` only, and find results go to the run log. Question 3 is below.

## Steps

1. **Tag rules (pure).** New `src/claudechestra/tags.py`:
   - `TAG` regex.
   - `normalize_tag(raw) -> str | None`: `None` when the tag is empty after cleanup, `ValueError` when it is invalid.
   - `normalize_tags(raws) -> list[str]`: deduplicated.
   - `note_tags(text) -> tuple[str, ...]`: frontmatter `tags` (list, or a string split on commas and spaces) plus inline `#tag` words outside fenced code. Malformed YAML gives `()`; invalid tags are skipped.
   - `tag_matches(wanted, have)`: exact match, or `have` starts with `wanted/`.

   `notes/skills.py` (034) switches to `normalize_tags`, so the rules have one source. Its existing tests stay green.
2. **KB tag search.**
   - `NoteRef.tags: tuple[str, ...] = ()`.
   - `KnowledgeBase.search(query, scope=None, tags=())`.
   - `MarkdownKnowledgeBase.search`: the query may be empty when tags are given. A note must have all wanted tags. Every hit carries its tags.
   - `ScopedKnowledgeBase.search` passes `tags` through.
   - Fakes and test KBs implementing the Protocol are updated (`tests/test_interfaces.py`, any others found).
3. **Read-only KB Protocol.**
   - Split `KnowledgeBase` into `KnowledgeReader` (`search`, `read`) and `KnowledgeBase(KnowledgeReader)`, which adds `write`. This is the "small focused interfaces" rule.
   - The planner depends on `KnowledgeReader` only, so the type checker enforces that it is read-only.
4. **Planner KB tools.**
   - `planner/kb_tools.py` (pure plus a thin dispatcher):
     - `KB_TOOLS`: two tool definitions.
     - `run_kb_tool(reader, name, input) -> (content, is_error)`: results are JSON text; `kb_read` truncates to 20,000 characters with a marker; `KBPathError`, `FileNotFoundError` and invalid input become `is_error`.
   - `ClaudePlanner(..., kb: KnowledgeReader | None = None)`. With `None`, no KB tools are sent and behavior is exactly as today, so the existing tests are unchanged.
   - `plan` keeps the outer two-attempt retry. Each attempt runs a conversation:
     - If a response has KB `tool_use` blocks and no skill `tool_use` blocks, the planner appends the assistant content (blocks dumped with `model_dump(exclude_none=True)`) and a user turn of `tool_result` blocks, then sends again.
     - Otherwise the response is the answer. Any KB calls in it are dropped (logged at INFO) before `_read_answer`.
     - After 8 KB calls, further KB calls get `is_error` "lookup limit reached; answer now".
     - If Claude still only looks things up after 2 more requests, the attempt is invalid with "kept looking up notes instead of answering", which feeds the existing retry.
   - `build_tools` refuses a skill whose tool name equals a KB tool name (cannot happen with `__` names, but the check is cheap).
   - The planner request log line gains `kb_calls=N` for the attempt. Each KB call is logged at DEBUG.
   - `prompt.py` `SYSTEM_PROMPT` gets the KB guidance, only when KB tools are on: `system_prompt(kb: bool)`. `SYSTEM_PROMPT` stays the no-KB text.
   - `make_claude_planner(..., kb)`. The daemon passes a **separate** `MarkdownKnowledgeBase(vault)` instance, so the runner's touched paths are never mixed with the planner's.
5. **`notes.find_notes`.** Inputs:
   - `query: str = ""`.
   - `tags: list[str] = []` (normalized, at most 10).
   - `scope: str | None`.
   - A model validator requires a query or tags.

   `run` returns a message listing the matches, or "no notes found", with `outputs=[]`. `preview` gives no outputs and no commands.
6. **`notes.edit_note`.** Inputs:
   - `path`: must be `notes/...md`, with no `..`, no absolute path and no leading `/`. It is checked by a validator whose message says only `KB/notes/` notes can be edited.
   - `edits: list[Edit]`, from 1 to 20.
     - `Edit` is a flat model `{op: Literal["replace","append","add_tags","remove_tags"], old_text?, new_text?, text?, tags?}`. A model validator requires exactly the fields its `op` needs.
     - The schema is flat rather than a discriminated union, so the tool schema stays simple for Claude.

   Behavior:
   - `run` reads the note and applies the edits in memory. On the first failure it raises `ValueError("edit N (op): reason")` and writes nothing. Otherwise it writes once.
   - The tag operations use a `ruamel.yaml` round trip on the frontmatter only:
     - The body bytes and the other keys are kept.
     - A missing block is created.
     - An empty `tags` key is removed, and so is a block left with no keys.
   - `preview` returns `["KB/<path>"]`.
7. **Manifest.** Both skills are added and the version becomes `0.3.0`. `test_module.py` lists three skills.
8. **e2e.** In `tests/e2e/test_lifecycle.py` an edit step on an existing `KB/notes/` note goes plan, approve, run, commit. The agent commit touches that note plus `Agent/` only.
9. **Specs.** Companion PR `core-035-find-and-edit-notes` into `claudechestra-develop` `main`:
   - `core.md`: the Planner KB tools and lookup cap, `KnowledgeReader` and `KnowledgeBase`, search `tags`, `NoteRef.tags`, and the notes skills.
   - `safety.md`: the planner reads the KB read-only while planning; note text is data; edits are only under `KB/notes/`, by exact replacement.
10. **Verify.**
    - `make check`.
    - Coverage of `tags.py`, `vault/kb.py`, `planner/*`, `notes/*`.
    - `-m llm`, extended with one live test: a real planner plans an edit on a temp KB note via `kb_search` or `kb_read`, and the planned step's `path` and `old_text` match the note.

## Tests first (per step)

- **1:** `tests/test_tags.py`:
  - Normalization cases carried over from 034, plus tag parsing:
    - list form, scalar `a, b` form, inline `#tag`, `#tag` inside a code fence ignored, headings ignored, URLs with `#anchor` ignored, all-digit tags skipped, malformed YAML gives `()`.
  - `tag_matches` nesting.
- **2:** `tests/vault/test_kb.py`:
  - Tags filter (frontmatter or inline), all tags required, parent matches child, an empty query with tags, an empty query without tags still gives `[]`, `NoteRef.tags` filled.
  - The existing `NoteRef` equality asserts gain `tags=()` where a note has no tags (the default makes most unchanged).
  - `ScopedKnowledgeBase` passes `tags` through.
- **3:** a type-level check: `tests/test_interfaces.py` assigns `MarkdownKnowledgeBase` to `KnowledgeReader`, and `mypy` checks it.
- **4:** `tests/planner/test_kb_tools.py` and new cases in `test_claude.py`. They use `FakeMessagesClient` with inline `message(...)` responses and an in-memory `FakeKnowledgeReader` in `tests/fakes.py` that has no `write`.
  - A search then a read, then an answer: two extra requests, the second request carries `tool_result` blocks with the KB JSON, and the plan is valid.
  - The KB tools are in `tools` only when a reader is given.
  - Mixed KB and skill tool use is treated as the answer, with the KB calls dropped.
  - The cap gives an `is_error` result.
  - A runaway lookup gives an invalid attempt, then the retry succeeds or `PlanningError` is raised.
  - A missing note or outside path gives `is_error` and planning continues.
  - `kb_read` truncation.
  - The system prompt mentions the KB only when enabled.
  - `make_claude_planner` passes the reader through.
- **5 and 6:** `tests/notes/test_find_note.py` and `tests/notes/test_edit_note.py`, using the real `MarkdownKnowledgeBase` and `ScopedKnowledgeBase` through the `Env` from `test_write_note.py` (moved to `tests/notes/env.py` to share it). The cases are the task's list.
- **8:** the e2e scenario above.

## Files touched

- New:
  - `src/claudechestra/tags.py`, `src/claudechestra/planner/kb_tools.py`.
  - `tests/test_tags.py`, `tests/planner/test_kb_tools.py`, `tests/notes/env.py`, `tests/notes/test_find_note.py`, `tests/notes/test_edit_note.py`.
- Changed:
  - `models.py` (`NoteRef.tags`) and `interfaces.py` (`KnowledgeReader`, `search` signature).
  - `vault/kb.py`, `runner/context.py`.
  - `planner/claude.py`, `planner/prompt.py`, `planner/tools.py`, `planner/__init__.py`.
  - `daemon.py`.
  - `notes/skills.py`, `notes/claudechestra.toml`.
  - `tests/fakes.py`, `tests/test_interfaces.py`, `tests/vault/test_kb.py`, `tests/planner/test_claude.py`, `tests/planner/test_claude_llm.py`, `tests/notes/*`, `tests/e2e/*`, `tests/rundeps.py` (if the daemon wiring needs it).

## Deviations from the task

- Tag rules live in a new pure `claudechestra/tags.py`, not in `vault/kb.py`, because both the KB adapter and the notes skills use them. This keeps the domain logic out of the adapter.
- `KnowledgeReader` is split out of `KnowledgeBase`, so the planner is read-only by type and not only by convention.

## Risks and [Guess]es

- [Guess] Cap of 8 KB calls, then 2 grace requests before the attempt counts as invalid. `kb_read` truncates at 20,000 characters, and `kb_search` returns up to 20 hits.
- [Guess] A response mixing KB and skill tool use is the answer, and its KB calls are ignored.
- [Guess] Inline `#tags` inside fenced code are ignored. Indented code and inline code spans are not special-cased.
- [Guess] Frontmatter `tags` given as a string are split on commas and whitespace.
- [Guess] `append` adds one blank line before the text when the note does not already end with one.
- [Guess] The `Edit` schema is flat, not a discriminated union.
- **Risk:** the planner loop sends prior assistant blocks back. With the server-side fallback beta, a response served by the fallback model is still a valid assistant turn. The live llm test covers a real loop.
- **Risk:** a larger planner prompt and more requests per plan cost more. KB tools are only offered when a reader is given; in the daemon that is always.

## Open questions for the reviewer

1. **One PR or two** (task question 3)? I recommend **one PR with one commit per part** (tags, KB search, planner, skills). Parts 1 and 2 have no user-visible effect without the skills, and you have been merging straight after review, so a stacked second PR adds overhead without making review easier. Say if you prefer two.
2. Questions 1 and 2 follow the recommendations: edits only in `KB/notes/`, and find results in the run log. Say if either should change.
