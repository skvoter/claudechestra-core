# Plan 014 — Claude planner (tool use)

## Summary

Add `ClaudePlanner`, the default `Planner`: one Messages API request carrying the task and
one tool per enabled skill. The `tool_use` blocks in the response become `Step`s (never
executed), text blocks become the summary. Each step is validated against the skill (tool
exists, inputs pass the pydantic model, risk taken from the skill, outputs/commands from
`skill.preview`). Invalid output gets one retry with the errors appended; then
`PlanningError`. The Anthropic client sits behind a small `MessagesClient` Protocol so default
tests replay recorded responses offline; one `llm`-marked test calls the real API.

Compatibility with the orchestrator (012): signature stays
`plan(task, skills, run_id) -> Plan`; the returned `plan.run_id` is the one passed in; failures
raise (the orchestrator catches any exception, writes `TypeName: message` into the plan markers
and does not retry until the note changes); a zero-step plan is valid (rendered as "No steps:
nothing will run.").

Model id: `CoreConfig.planner_model` already defaults to `claude-opus-5-5`
(`DEFAULT_PLANNER_MODEL` in `config.py`), the latest Claude model now. No config change needed.

## Steps

1. **Dependency.** `uv add anthropic` (1.x, current release). `make check` still green.
2. **Tool names** (`planner/tools.py`, pure): `tool_name(skill_name) -> str` maps `.` to `__`
   and checks the result against `^[a-zA-Z0-9_-]{1,64}$`; `build_tools(skills) -> (tools,
   by_tool_name)` builds the tool definitions (`name`, `description`,
   `input_schema = skill.inputs.model_json_schema()`) and the reverse lookup dict. The reverse
   mapping is the dict, not a string inverse, so it is exact. A skill name that maps to an
   invalid tool name, or two skills that map to the same tool name, raise `PlanningError`.
   Tools are sorted by name so the request is deterministic (prompt-cache friendly).
3. **Prompt** (`planner/prompt.py`, pure): `SYSTEM_PROMPT` constant (plan, don't execute; one
   tool call per step, in execution order; only listed tools; use the paths given in the
   task's inputs, don't invent paths; if no tool fits, call no tool and say why in text; keep
   the text a short summary of the plan) and `user_message(task, max_steps) -> str` with the
   task title, body, `inputs` list, `skill_hint` (if any) and the owner's re-plan comment
   (`owner_comment`, if any), clearly labelled; plus `retry_message(errors) -> str` that
   appends the validation errors and asks for a corrected plan.
4. **Validation** (`planner/claude.py`, pure part): `parse_response(message, by_tool_name,
   output_dir, max_steps) -> Plan-parts | list[str] errors`. Rules:
   - `stop_reason == "refusal"` or `"max_tokens"` → `PlanningError` straight away (no retry:
     a retry with the same prompt is unlikely to help, and a truncated `tool_use` input
     cannot be trusted).
   - Unknown tool name → error. Inputs fail `skill.inputs.model_validate` → error (pydantic
     messages, per step). `skill.preview` raising → error.
   - More than `max_steps` tool calls → error.
   - No tool calls and no text → error (nothing to show the owner). No tool calls with text →
     valid zero-step plan, the text is the summary.
   - `Step.inputs = validated.model_dump(mode="json")` (normalised, defaults filled) [Guess];
     `Step.risk = skill.risk` always — any `risk` the model puts in the input is either
     rejected by the skill model (`extra="forbid"`) or ignored, never copied.
   - Thinking / other block types are ignored. Summary = text blocks joined, stripped.
5. **`ClaudePlanner`** (`planner/claude.py`):
   `ClaudePlanner(client: MessagesClient, model: str, output_root: Path, max_steps: int = 10)`.
   `plan(task, skills, run_id)`: no skills → `PlanningError("no enabled skills")` without an
   API call [Guess]; build tools; send request; parse; on errors send one retry request
   (fresh single-turn request: same system + tools, user message = original + errors)
   [Guess, see Risks]; errors again → `PlanningError` listing them. Output dir for previews is
   `output_root / run_id`, the same path the orchestrator gives the runner.
   Anthropic SDK errors (`anthropic.APIError`) are wrapped as
   `PlanningError("Claude API error: <class>: <message>")` so the note shows a readable line.
6. **Adapter** (`planner/claude.py` or `planner/anthropic_client.py`):
   `MessagesClient` Protocol with one method
   `create(*, model, max_tokens, system, tools, messages) -> BetaMessage`.
   `AnthropicMessages(client: anthropic.Anthropic)` implements it via
   `client.beta.messages.create(..., tool_choice={"type": "auto"},
   betas=["server-side-fallback-2026-07-01"], fallbacks="default")` [Guess, see open
   question 1]. `max_tokens=16000` (non-streaming). No `thinking`/`effort` params: Opus 5.5
   runs adaptive thinking by default and leaving them out keeps any configured model valid
   [Guess]. Forced `tool_choice` is not used (400 on Opus 5.5).
   `make_claude_planner(secrets: SecretStore, model: str, output_root: Path) -> ClaudePlanner`
   reads `anthropic_api_key` from the secret store at construction; missing key raises
   `PlanningError` (message names the Keychain account, never a value). This is what 017's
   `build_daemon` will call. The key is passed only to `anthropic.Anthropic(api_key=...)`;
   never logged, never in a message or the note.
7. **Logging**: one INFO line per request (model, number of tools, stop_reason, served model if
   a fallback ran, usage token counts). No key, no request body.
8. `make check`, coverage, PR.

## Files touched

New:
- `src/claudechestra/planner/__init__.py` — exports `ClaudePlanner`, `PlanningError`,
  `make_claude_planner`.
- `src/claudechestra/planner/claude.py` — `PlanningError`, `MessagesClient`,
  `AnthropicMessages`, `ClaudePlanner`, `make_claude_planner`, response parsing.
- `src/claudechestra/planner/prompt.py` — system prompt and user/retry messages.
- `src/claudechestra/planner/tools.py` — skill ↔ tool name mapping and tool definitions.
  (Task lists only `claude.py`/`prompt.py`; a separate pure module keeps the "one place"
  for the name mapping and keeps `claude.py` small. Can fold into `claude.py` if preferred.)
- `tests/planner/__init__.py`, `tests/planner/test_tools.py`, `tests/planner/test_prompt.py`,
  `tests/planner/test_claude.py`, `tests/planner/test_claude_llm.py` (marked `llm`).
- `tests/planner/recordings/*.json` — response bodies: `two_steps.json`, `no_tool.json`,
  `unknown_tool.json`, `invalid_inputs.json`, `risk_in_input.json`, `refusal.json`,
  `max_tokens.json`, `too_many_steps.json`. Hand-written in the real API response shape
  (ids/usage made up; no real data), loaded with `BetaMessage.model_validate`.

Changed:
- `pyproject.toml`, `uv.lock` — `anthropic` dependency.
- `tests/fakes.py` — `FakeMessagesClient` (returns queued `BetaMessage`s, records each
  request's kwargs, can raise a given exception). Reusable by 017/018.

No changes to `interfaces.py`, `models.py`, `config.py`, `orchestrator.py`.

## Tests first

All default tests are offline: `FakeMessagesClient` + recordings, the real fake module skills
(`tests/fake_module/skills.py` `Echo`) plus small local skills where a pattern is needed
(e.g. a skill with a module id containing `-`, a `destructive` skill, a skill with a nested
inputs model). No `unittest.mock`.

`test_tools.py`
- `audio.master_track` → `audio__master_track`; `video-tools.cut` → `video-tools__cut`;
  round-trip through `build_tools` lookup for every pattern (dots, dashes, underscores, digits).
- Invalid result (too long, illegal char such as space) → `PlanningError`.
- Collision (`a.b__c` and `a__b.c`) → `PlanningError`.
- Tool definition uses the skill's description and `inputs.model_json_schema()`; tools sorted.

`test_prompt.py`
- User message contains title, body, inputs paths; contains `skill_hint` and `owner_comment`
  only when present.
- Retry message contains every error string.

`test_claude.py`
- Recorded response with two `tool_use` blocks → `Plan` with two steps in order, skill names
  mapped back, inputs validated, outputs from preview under `output_root/run_id`, summary from
  text, `plan.run_id == run_id`.
- Request sent to the fake: model id passed through, tools from skills, system prompt, owner
  re-plan comment present in the user message.
- No `tool_use`, text only → zero-step plan with that text as summary (renders via
  `render_plan` without error).
- Unknown tool → one retry whose user message carries the error → second response valid →
  plan. Unknown tool twice → `PlanningError`; exactly two requests made.
- Invalid inputs twice → `PlanningError` naming the step and field.
- Risk: skill with `risk="destructive"`; model input also states `"risk": "read"` → either
  rejected as an extra field (skill model forbids extras) or, for a permissive skill model,
  ignored; step risk is `destructive` either way.
- More than `max_steps` tool calls → retry → `PlanningError`.
- `refusal` / `max_tokens` stop reasons → `PlanningError`, one request only.
- No skills → `PlanningError`, no request made.
- SDK error (`anthropic.APIConnectionError` built with a dummy `httpx2.Request`, raised by the
  fake) → `PlanningError` with the class name, chained.
- `make_claude_planner` with a fake `SecretStore` lacking the key → `PlanningError` naming
  `anthropic_api_key`; with a dummy key (`"test-key-not-real"`) → returns a `ClaudePlanner`
  (no network call made at construction).
- Orchestrator integration (one test): `Orchestrator` with `ClaudePlanner` + fake client +
  existing fakes, a `new` task → note `planned` with the rendered plan.

`test_claude_llm.py` (`@pytest.mark.llm`, skipped by default via `addopts`; inside, skipped
when no key is found in the Keychain or `ANTHROPIC_API_KEY`)
- Real API, fake `Echo` skill, task "write hello to a file" → at least one valid
  `fake.echo` step.

## Spec updates (in `/Users/skvoter/code/claudechestra/specs`, listed in the PR)

- `core.md` Planner section: single request, no tool-result loop; tool name mapping
  `.` ↔ `__`; one retry with validation errors, then `PlanningError` [Guess]; risk always from
  the skill; refusal/max_tokens are errors; server-side refusal fallback [Guess].
- `core.md` interface table line 12 still shows `Planner.plan(task, skills)`; fix to
  `plan(task, skills, run_id)` to match the code (small targeted edit, re-read first).

## Risks and [Guess]es

- [Guess] Retry is a fresh single-turn request with the errors appended, not a continuation
  with `tool_result` error blocks. Continuation would mean faking tool results for calls that
  were never executed, and with preserved thinking on Opus 5.5 the history must be replayed
  byte-exact. A fresh request is simpler and stateless; cost is one more full prompt.
- [Guess] `Step.inputs` stores the validated, normalised dump (`mode="json"`), so the plan the
  owner approves shows exactly what the runner will validate again.
- [Guess] No enabled skills → `PlanningError` without calling the API (saves a paid call; the
  orchestrator's fingerprint stops repeats).
- [Guess] Server-side refusal fallback (`fallbacks="default"`, beta
  `server-side-fallback-2026-07-01`) on every request. The Claude API skill recommends it
  for Opus 5.5. With `"default"`, models without a fallback just keep the refusal, so a
  different `planner_model` stays valid; but it pins the beta endpoint.
- [Guess] No `thinking`/`effort` params (Opus 5.5 defaults: adaptive thinking, effort
  `medium`). Planning a few steps is light work; `medium` should do.
- [Guess] `max_tokens=16000` non-streaming; `max_steps=10` default from the task.
- Pydantic `model_json_schema()` output (`title`, `$defs`/`$ref` for nested models) goes to the
  API as-is. `strict: true` is not used since pydantic schemas don't always meet its
  requirements (`additionalProperties: false`, all required); we validate ourselves.
- The `llm` test costs a little money and needs a key; it never runs in default CI.
- anthropic 1.x pulls `httpx2`; check it installs cleanly with the locked deps.

## Open questions

1. Keep the server-side refusal fallback on by default, or plain refusal → `PlanningError`?
   (Plan: on.)
2. Should the effort level be configurable (`planner_effort` in config), or leave the model
   default for now? (Plan: leave it; no config change.)
3. Missing API key: fail at construction (daemon won't start) as planned, or fall back to the
   SDK's own credential lookup (`ANTHROPIC_API_KEY` / `ant auth login`)? Spec says Keychain
   only, so plan fails.
4. OK to add `planner/tools.py` beyond the files listed in the task?

## Review decisions (approved)

1. Server-side refusal fallback (`fallbacks="default"`) stays on by default.
2. No `planner_effort` config for now.
3. API key from the Keychain only: `make_claude_planner` fails if the key is missing; no
   fallback to `ANTHROPIC_API_KEY` or the SDK's own lookup. Task 016's doctor reports a
   missing key. (The `llm` test therefore also reads the key from the Keychain only.)
4. `planner/tools.py` as a separate module is fine.

All [Guess] items above are accepted.
