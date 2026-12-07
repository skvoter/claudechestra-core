# 014 — Claude planner (tool use)

## Context

Phase 1 default `Planner` (`../specs/core.md` Planner): sends the task plus enabled skills' tool schemas to Claude, gets back proposed steps, validates them, and returns a `Plan`. The planner never executes anything. Depends on 002, 004 (model id, secret store), 013 (registry; tests can use fake skills).

Read the `claude-api` skill before starting for the current SDK, model ids and tool-use format.

## Reasoning

- Tool use maps one-to-one: each skill = one tool, its pydantic `inputs` schema = `input_schema`, its `description` = tool description. Claude's `tool_use` blocks are collected as steps, **not executed**.
- The Anthropic client is the true network boundary: inject a small `MessagesClient` protocol; tests use a fake returning recorded responses. One opt-in `llm`-marked test calls the real API.

## Implementation

### Files

```
src/claudechestra/planner/__init__.py
src/claudechestra/planner/claude.py
src/claudechestra/planner/prompt.py
tests/planner/test_claude.py
tests/planner/recordings/*.json
```

Add `anthropic` as a dependency.

### `ClaudePlanner(client, model, max_steps=10)`

- Build tools from skills. **Tool names can't contain dots** (`^[a-zA-Z0-9_-]{1,64}$`): map `audio.master_track` ↔ `audio__master_track` in one place.
- System prompt (`prompt.py`): you are planning, not executing; call one tool per step, in order; use only listed tools; use paths from the task's `inputs`; if no tool fits, call no tool and explain why. Include the owner's re-plan comment (`task.owner_comment`) and `skill_hint` when present.
- Single request (no tool-result loop): the response's `tool_use` blocks become steps, text blocks become the summary.
- Validate each step: tool exists, inputs pass the skill's pydantic model, risk taken from the skill (never from the LLM). Fill `outputs` and `commands` from `skill.preview(inputs, output_dir)`.
- Invalid output → one retry with the validation errors appended [Guess]; then raise `PlanningError`.
- API key from the secret store at construction; never logged, never put in the note.

### Tests to write first

- Recorded response with two `tool_use` blocks → `Plan` with two validated steps, previews filled, summary from text.
- Tool name mapping round-trips for every skill name pattern.
- Unknown tool or invalid inputs → retry, then `PlanningError`.
- Risk on the step comes from the skill even if the model tries to state one.
- Re-plan comment appears in the request sent to the fake client.
- `@pytest.mark.llm`: real API with a fake echo skill returns at least one valid step (skipped without a key).

## Acceptance criteria

- No network in default tests; `llm` test opt-in only.
- Model id configurable (task 004), default the latest Claude model at implementation time.
- `make check` passes; PR into `develop`.

## Out of scope

- Local-model planner (open question #6 in decisions.md). LLM access for skills (Phase 4).

## Open questions

- Long-term Claude API vs local model (decisions.md #6). Doesn't block; this is the default implementation behind `Planner`.
