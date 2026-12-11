# Plan 043: Refuse bad step inputs at planning (`Skill.check`)

## Summary

Add an optional skill hook `check(inputs, ctx)` (`CheckedSkill` Protocol) that can refuse a
step using the module's settings, a read-only KB and a jailed `exists`. The planner calls it
after input validation and before `preview`, so a refusal goes through the existing single
retry; the runner calls it in its pre-run validation, so a step that became invalid between
plan and approval fails the run before anything is created. Skills without `check` (all of
`notes`) behave exactly as before.

## Steps

1. **Jail: shared read-root test.** Add `readable_path(path, roots) -> Path | None` to
   `runner/jail.py` (absolute-path check + `resolve` + `_inside` against the given roots;
   `None` instead of raising). `PathJail.check_read` keeps its behaviour and reuses the same
   helpers, so resolution is written once.
2. **Interfaces.** In `interfaces.py`:
   - `CheckContext(Protocol)`: `settings: BaseModel` (property), `kb: KnowledgeReader`
     (property), `exists(path: str | Path) -> bool`.
   - `CheckedSkill(Skill, Protocol)`, `@runtime_checkable`, with
     `check(self, inputs: BaseModel, ctx: CheckContext) -> None`.
   - Export both from `claudechestra/__init__.py` too, beside `ModuleRef` (`Skill` itself lives
     in `claudechestra.interfaces`, which also exports them).
3. **`StepCheckContext`** (new `claudechestra/checks.py`, frozen dataclass): `settings`, `kb`,
   `read_roots`; `exists(path)` = `readable_path(path, read_roots)` is not `None` and
   `.exists()`. Never raises for a bad/outside path; answers files and folders alike.
   Plus one helper used by both callers:
   `run_check(skill, inputs, ctx) -> str | None` – returns `None` for a skill that is not a
   `CheckedSkill` or passes; the `ValueError` message on refusal; and
   `check failed: <Type>: <msg>` for any other exception.
4. **Read-only KB view.** `ReadOnlyKnowledge` (in `checks.py`): wraps a `KnowledgeReader`
   and exposes only `search`, `read`, `list_notes`, so a `check` can't reach `write` even by
   duck typing on the real `MarkdownKnowledgeBase`.
5. **Planner.** `ClaudePlanner.__init__` gets keyword args `skills: SkillLookup | None = None`
   and `read_roots: Sequence[Path] = ()`. `_read_answer` gets a `check_context(skill) ->
   CheckContext | None` callable; after `model_validate` and before `preview` it calls
   `run_check`; a refusal becomes `step N (skill): <message>` in `errors` (and the step is
   skipped, like an invalid input). `make_claude_planner` and `build_daemon` pass the
   registry and `config.allowed_inputs`.
   - KB for the context: the planner's `kb` when set, else an empty reader (see Guess 2).
6. **Runner.** `_preflight` calls `run_check` after inputs validate, with
   `StepCheckContext(settings, ReadOnlyKnowledge(self._kb), self._read_roots)`; a refusal is
   `step N (skill): <message>` and fails the run before the output dir is made (same path as
   invalid inputs today, so the run log lists it and nothing is written).
7. **Docs.** `README` not needed (no owner-visible change beyond the error text). Module
   docstrings in `planner/claude.py` and `runner/local.py` updated.
8. **Specs (companion, `claudechestra-develop`).** `module-contract.md`: `check` under the
   skill rules (optional; `ValueError` message is shown to Claude and the owner; read-only;
   no file contents, commands or writes; never repeat it in `run`). `core.md`: planner step
   order (validate → check → preview) and runner pre-run validation.

## Files touched

- `src/claudechestra/runner/jail.py` – `readable_path` (new function), `check_read` reuses it.
- `src/claudechestra/interfaces.py` – `CheckContext`, `CheckedSkill`.
- `src/claudechestra/__init__.py` – export them.
- `src/claudechestra/checks.py` (new) – `StepCheckContext`, `ReadOnlyKnowledge`, `run_check`.
- `src/claudechestra/planner/claude.py` – constructor args, `_read_answer` check call,
  `make_claude_planner` args.
- `src/claudechestra/runner/local.py` – `_preflight` check call.
- `src/claudechestra/daemon.py` – pass registry + read roots to the planner.
- `tests/fakes.py` – `ProfileSettings`-style settings + `CheckedPathSkill` fake.
- Tests: `tests/test_checks.py` (new), `tests/planner/test_claude.py`,
  `tests/runner/test_local.py`, `tests/runner/test_jail.py`, `tests/test_interfaces.py`.

## Tests first

All with real objects/fakes; no `unittest.mock`.

- **Fake** (`tests/fakes.py`): `CheckedSettings(allowed: Path, profiles: str)` and
  `CheckedPathSkill` (`fake.checked`, risk `read`, inputs `path`, `profile`): `check` raises
  `ValueError` when `path` isn't under `settings.allowed`, when `ctx.exists(path)` is false,
  or when `ctx.kb` has no note `KB/<profiles>/<profile>.md`; and a `BrokenCheckSkill` whose
  `check` raises `RuntimeError`.
- `test_jail.py`: `readable_path` – inside a root → resolved path; outside → `None`;
  relative/empty → `None`; `..` escape → `None`; symlink out of the root → `None`.
- `test_checks.py`:
  - `StepCheckContext.exists`: true for a file and for a folder in a read root (`tmp_path`);
    false for a missing file; false for an existing file outside every root; false for a
    `..` escape and for a symlink pointing out; false for a relative path; never raises.
  - `run_check`: `None` for a skill without `check` (`notes.write_note`-like fake);
    refusal message; `check failed: RuntimeError: ...` for other exceptions.
  - `ReadOnlyKnowledge` has no `write` attribute and forwards reads.
  - `isinstance(CheckedPathSkill(), CheckedSkill)` is true; a plain fake skill is not.
- `test_claude.py` (fake `MessagesClient`):
  - refused step → second request contains the check message; valid second answer → plan.
  - refused twice → `PlanningError` whose message contains the skill's message.
  - a skill without `check` plans exactly as before (existing tests stay green).
  - `check` receives its own module's settings when two modules with different settings are
    in the registry.
  - a `check` raising `RuntimeError` is reported as `check failed: RuntimeError: ...` (retry,
    then `PlanningError`), not raised.
  - `preview` is not called for a refused step.
- `test_local.py`:
  - a refused step fails the run before any step starts; `FakeRunLog` has the message;
    output dir is not created; an earlier valid step did not run.
  - a `check` raising `RuntimeError` fails the run the same way, with the message.
  - a passing check runs normally (settings and read roots reach the context).

## Spec updates

`module-contract.md`, `core.md` in `claudechestra-develop` (see step 8).

## Risks and [Guess]es

- **[Guess] 1 – `~` is not expanded by `exists`.** The task says "resolves the path like the
  jail does (`~` expanded …)", but the jail does **not** expand `~`: it refuses relative
  paths, and `~/x` is relative. If `exists` expanded `~`, a step could pass the check and then
  fail when `ctx.files` refuses the same path at run time. I plan to follow the jail exactly
  (no expansion; `~/…` → `False`), and the skill should normalise its own input (e.g. a
  pydantic validator calling `expanduser`), which also makes the plan show the real path.
- **[Guess] 2 – planner without a lookup.** `ClaudePlanner` built without `skills=` (old
  tests, custom wiring) skips `check` rather than failing; the daemon always passes it. A
  planner without a `kb` gives the context an empty reader.
- **Checks run in the daemon process.** Both calls run module code in the core process (the
  runner's pre-run validation happens in the parent, before the niced child starts), with no
  timeout; `preview` already does the same in the planner. The contract will say `check` must
  be quick and touch nothing but `ctx`. Not sandboxed – same trust level as `preview`.
- **Exports.** The task says "next to `Skill`": `Skill` is only exported from
  `claudechestra.interfaces`; I export the new names there and from `claudechestra`.

## Open questions for the reviewer

1. OK to not expand `~` in `exists` (Guess 1)?
2. Branch: session rules allow pushing only `claude/core-tasks-43-44-lt5zih`, not
   `043-skill-check-at-planning`. Plan: do 043 then 044 on that one branch, one commit series
   per task, one PR into `develop`; specs on the same-named branch in `claudechestra-develop`.
   OK, or do you want separate branches/PRs?
