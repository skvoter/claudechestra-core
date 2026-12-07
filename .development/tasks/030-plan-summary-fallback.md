# 030 — Never render an empty plan summary

## Context

In the live check for task 028 (2026-12-08, `claudechestra-vault-test`, run `20261208-0231-32ce`), the real planner answered with one `tool_use` block and no text. The plan in the note read:

```
**Summary:** 

### Step 1: `notes.write_note`
```

The spec allows this ("No tool call plus an explanation is a valid zero-step plan"; text blocks become the summary, core.md › Planner), and the system prompt already asks for a summary (`planner/prompt.py`: "Write a short summary of the plan as text…"). The model sometimes skips it when the plan is a single obvious tool call. On a phone the empty line looks like something is broken, and the owner loses the one-line "what will happen" before approving.

Relevant code:
- `planner/claude.py::_read_answer` builds `summary` by joining the text blocks. A plan with neither calls nor text is already an error (`if not calls and not summary`).
- `plan_render.py::render_plan` always writes `**Summary:** {summary}`. **The approval gate hashes the rendered text** (`plan_sha`). When a plan is approved, the orchestrator re-renders the hidden plan data and compares hashes.

## Reasoning

Options considered:
- **Change the renderer to omit the line when the summary is empty.** Rejected. It changes the rendered text for existing plans: a plan written by 0.1.1 with an empty summary and approved after the upgrade would re-render differently, fail the hash check and be re-planned. That fails safe, but it's a needless migration hazard, and the owner still gets no summary.
- **Treat a missing summary as invalid and use the one retry.** Rejected. It spends an API call on a cosmetic problem, and it can still fail.
- **Fill in a deterministic summary in the planner when the model gives none.** Built from the steps, e.g. `1 step: notes.write_note.` or `2 steps: fake.echo, ops.say.`. The renderer and hash rules don't change, and the summary is part of the plan data, so the approval gate works as before. **Chosen.**
- **Also tighten the prompt:** "Always write the summary, even for a single step." It costs nothing and makes the fallback rarer. **Included.**

## Implementation

Tests first.

`tests/planner/test_claude.py`. These use the existing `FakeMessagesClient` answers; no API calls.
1. An answer with one `tool_use` and no text gives the summary `"1 step: <skill>."`.
2. Two tool calls and no text give `"2 steps: <a>, <b>."`. Skill names are listed in order and repeats are kept.
3. An answer with whitespace-only text counts as no text and gets the fallback.
4. When the model writes text, its summary is used unchanged (an existing test may already cover this; keep it).
5. The existing case with no calls and no text is still an error.

`tests/planner/test_prompt.py`:
6. `SYSTEM_PROMPT` asks for a summary even for a single step.

Code:
- `planner/claude.py`:
  - Add a pure helper `fallback_summary(steps: Sequence[Step]) -> str`.
  - In `_read_answer` (or where `Plan` is built), use it when `summary` is empty and there are steps.
  - Zero steps with no text stays an error.
- `planner/prompt.py`: change the summary bullet to "Always write a short summary of the plan as text, even for a single step: what will happen and why. The owner reads it on a phone, so keep it brief."

Spec (`claudechestra-develop/specs/core.md`, Planner): "If the answer has steps but no text, the summary is generated from the steps (`N step(s): a, b.`), so a plan never shows an empty summary." Mark it [Guess].

## Acceptance criteria

- Tests 1–6 pass; `make check` passes; changed planner code is 100% covered.
- `plan_render.py` and the hash rules are unchanged (no diff in that file).
- A plan with an empty summary written by 0.1.1 is still approvable after the upgrade: its hidden data and text render the same as before.
- Spec updated.

## Out of scope

- Any change to rendering or hashing.
- Rewriting existing notes that already show an empty summary.
- Model or parameter changes in the planner request.

## Open questions

- Wording of the fallback. Proposed: `1 step: notes.write_note.` Should it use the skill descriptions instead? Those are longer and written for the planner, not the owner.
