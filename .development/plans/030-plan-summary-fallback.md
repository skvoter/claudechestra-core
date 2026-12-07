# Plan 030 — Never render an empty plan summary

## Summary

When Claude's planning answer has steps but no text, the planner fills the summary from the steps: `1 step: notes.write_note.` or `2 steps: fake.echo, ops.say.`. The system prompt also asks for a summary "even for a single step". Rendering and hashing (`plan_render.py`) don't change, so plans written by 0.1.1 still pass the approval gate after the upgrade.

## Steps

1. **Plan commit:** this file.
2. **Tests (red).** Add these to `tests/planner/test_claude.py`, reusing the module's existing response builders and `FakeMessagesClient` (no mocks, no API):
   - `test_tool_call_without_text_gets_a_fallback_summary`: one call to the fake skill and no text block. Expected `plan.summary == "1 step: fake.<name>."`.
   - `test_two_calls_without_text_list_skills_in_order`: two calls and no text. Expected `"2 steps: <a>, <b>."`. If the two calls use the same skill, the name appears twice.
   - `test_whitespace_text_counts_as_no_text`: a text block of `"  \n"` plus one call gets the fallback.
   - Kept as is: `test_two_tool_calls_become_two_validated_steps` (the model's text is used unchanged), `test_text_only_answer_is_a_zero_step_plan` and `test_empty_answer_is_rejected`.

   In `tests/planner/test_prompt.py`:
   - `test_prompt_asks_for_a_summary_even_for_one_step`: `"even for a single step"` is in `SYSTEM_PROMPT`.
3. **Code (green).**
   - In `planner/claude.py`, add a pure, module-level `fallback_summary(steps: Sequence[Step]) -> str`. It returns `f"{n} step{'s' if n != 1 else ''}: {', '.join(s.skill for s in steps)}."`.
   - In `ClaudePlanner.plan`, build `Plan(steps=steps, summary=summary or fallback_summary(steps), run_id=run_id)`. A valid plan with an empty summary always has at least one step, because `_read_answer` already rejects no calls and no text. So `fallback_summary` is never called with zero steps. `_read_answer` stays unchanged.
   - In `planner/prompt.py`, change the summary bullet to: "Always write a short summary of the plan as text, even for a single step: what will happen and why. The owner reads it on a phone, so keep it brief."
4. **Hash compatibility test.** Add this to `tests/test_plan_render.py`: a plan with `summary=""` renders the line `**Summary:** ` and its hash is unchanged. I'll pin the hash of a small fixed plan, computed once from the current `render_plan`. This proves the upgrade doesn't break approval of plans written by 0.1.1. If an existing test already pins a rendered plan's hash, I'll reuse it instead of adding one.
5. **Verify:** `make check` and coverage. `planner/claude.py` and `planner/prompt.py` must stay at 100%. Confirm `git diff develop -- src/claudechestra/plan_render.py` is empty.
6. **Specs** (`claudechestra-develop`, its own branch and PR): in `specs/core.md` › Planner, add "[Guess] If the answer has steps but no text, the summary is generated from the steps (`N step(s): a, b.`), so a plan never shows an empty summary."
7. **Push and PR** into `develop`.

## Files touched

- `src/claudechestra/planner/claude.py`: adds `fallback_summary()`, used in `plan()`.
- `src/claudechestra/planner/prompt.py`: summary bullet wording.
- `tests/planner/test_claude.py`, `tests/planner/test_prompt.py`, `tests/test_plan_render.py`.
- Spec: `specs/core.md`.

No Protocol, model or rendering change.

## Risks and [Guess]es

- [Guess] The fallback wording `N step(s): skill.a, skill.b.` uses skill names, not descriptions. That's the open question from the task. Names are short and match the step headings right below.
- [Guess] The prompt change could shift the model's output slightly. That's cosmetic, and the existing prompt tests check the bullets.
- The live behaviour isn't re-checked against the real API in this task. The fake client covers it, and the next live check will show it.

## Open questions for the reviewer

- Wording: skill names, as proposed, or something else?
