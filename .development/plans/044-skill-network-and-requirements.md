# Plan 044: Network hosts and system requirements per skill

Builds on 043 (the planner gets a `SkillLookup` there).

## Summary

Two optional `[[skills]]` keys: `requires` (system tools for that skill only) and `network`
(hosts it reaches). A skill with a missing tool is *unavailable*: its module stays enabled,
the planner never sees it, the runner refuses it, and `doctor` / `module list` say why.
Declared hosts flow into each `Step.network`, are rendered in the plan (so the plan hash
covers them), compared by the runner like `risk`, and written to the run log. Nothing blocks
traffic yet; `safety.md` says so.

## Steps

1. **Manifest.** `manifest.py`:
   - `Host = Annotated[str, Field(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")]` plus an
     `AfterValidator` refusing an all-numeric name (so `1.2.3.4` fails; the pattern already
     refuses `*`, `:port`, uppercase).
   - `SkillEntry.requires: list[ToolName] = []` (non-empty, no `/` or whitespace),
     `SkillEntry.network: list[Host] = []`, a validator refusing duplicate hosts and tools.
2. **Loader.** `ModuleReport` gains
   `unavailable: tuple[tuple[str, str], ...] = ()` (full skill name, reason
   `missing system tool: <tool>`) and `network: Mapping[str, tuple[str, ...]]` (full skill
   name → hosts, available and unavailable skills alike, default empty).
   `_load_one` checks each entry's `requires` with the injected `which`; missing → listed in
   `unavailable`, left out of `skills`. Module-level `[requirements].system` keeps disabling
   the module. Validation problems still make the module invalid regardless.
3. **Registry / lookup.** `SkillRegistry` stores hosts; `SkillLookup` Protocol gets
   `network_for(skill_name) -> tuple[str, ...]` (raises `KeyError` like `get`). `Skill`
   Protocol unchanged.
4. **Model.** `Step.network: list[str] = []` (old plan data without it still parses).
5. **Planner.** Fill `network=list(lookup.network_for(skill.name))` when building a `Step`
   (`[]` without a lookup, see Guess 2).
6. **Plan render.** `- **Network:** youtube.com, youtu.be` right after `Risk`, only when
   non-empty, hosts shown with `_visible`. Empty → output identical to today, so hashes of
   existing plans don't change.
7. **Runner.** `_preflight`: after the risk check, refuse
   `step N (skill): network mismatch: step says [...], skill declares [...]` when
   `step.network != list(network_for(...))`. An unavailable skill isn't in the registry, so
   it is already refused; reword that error to `unknown, disabled or unavailable skill`.
8. **Run log.** `MarkdownRunLog.step` adds a `Network: a, b` line under the step heading when
   the step declares hosts.
9. **Status / module list.** `ModuleStatus` gains `unavailable: list[str] = []`
   (`<skill>: <reason>`) and `network: dict[str, list[str]] = {}`; filled by `cli._listing` and
   `daemon.build_daemon`. Text `module list` adds indented lines
   `  skill <name> unavailable: missing system tool yt-dlp` and
   `  skill <name> network: youtube.com, youtu.be`; `--json` carries both fields.
10. **Doctor.** `check_modules` adds, per module, a `warn` result per unavailable skill:
    `skill audio_mastering.download_track unavailable: missing system tool yt-dlp` (hint
    `brew install yt-dlp`), and one `ok` result per available network skill:
    `skill audio_mastering.download_track network: youtube.com, …`. JSON output is the same
    results, so it carries both.
11. **README.** Explain the Network line in a plan, `requires` and that hosts are declared,
    not enforced.
12. **Specs (companion, `claudechestra-develop`).** `module-contract.md` (the two keys and
    host rules), `safety.md` (network declared per skill, approved in the plan, checked by the
    runner, not blocked until the sandboxing decision; downloads only; denylist stays),
    `core.md` (Step `network`, plan Network line, doctor / module list lines).

## Files touched

- `src/claudechestra/modules/manifest.py`, `modules/loader.py`, `modules/registry.py`
- `src/claudechestra/interfaces.py` (`SkillLookup.network_for`)
- `src/claudechestra/models.py` (`Step.network`, `ModuleStatus` fields)
- `src/claudechestra/planner/claude.py`, `plan_render.py`, `runner/local.py`, `runner/audit.py`
- `src/claudechestra/doctor.py`, `cli.py`, `daemon.py`
- `README.md`
- Tests: `tests/modules/test_manifest.py`, `test_loader.py`, `test_registry.py` (or existing
  registry tests), `tests/planner/test_claude.py`, `tests/test_plan_render.py`,
  `tests/runner/test_local.py`, `tests/runner/test_audit.py`, `tests/test_doctor.py`,
  `tests/test_cli_module.py`, `tests/test_models.py`; fakes for a network skill in
  `tests/fakes.py` and the loader's fake packages in `tests/modules/conftest.py`.

## Tests first

- Manifest: `requires` and `network` parse; `*.x.com`, `1.2.3.4`, `x.com:443`, `YouTube.com`,
  `localhost` (no dot), duplicates are refused with `skills.0.network…` in the message.
- Loader (fake `which`, fake entry-point packages): missing skill tool → module `enabled`,
  other skills present, `unavailable == (("m.dl", "missing system tool: yt-dlp"),)`; missing
  module tool still → `disabled`; hosts reported in `network`.
- Registry: unavailable skill not in `enabled_skills()`, `get` raises; `network_for` returns
  hosts, `()` for a skill without them.
- Planner: a network skill's step carries its hosts; a plain skill gives `[]`.
- Plan render: Network line only when non-empty; an old plan (no `network`) renders
  byte-identical to before (golden string); changing hosts changes `plan_sha`; round-trip via
  the data line keeps hosts; old data JSON without `network` parses.
- Runner: hosts differ → refused before anything runs, message names both lists; unavailable
  skill refused; matching hosts → runs, `FakeRunLog` step received the hosts.
- Audit: `MarkdownRunLog.step` writes the Network line only when non-empty.
- Doctor: warn line for an unavailable skill with the exact acceptance text; ok line listing
  the network skill's hosts; `render_json` contains both.
- `module list`: text and `--json` show unavailable skills and network hosts.

## Spec updates

See step 12; companion change in `claudechestra-develop`.

## Risks and [Guess]es

- **[Guess] 1 – exact host comparison.** The runner compares `step.network` to the
  declaration as ordered lists (the planner copies the declaration order); a module update
  that only reorders hosts between plan and run fails the run. Safe direction; simplest.
- **[Guess] 2 – planner without a lookup** gives `network=[]`; the runner then refuses a
  network skill's step as a mismatch. The daemon always passes the lookup (same as 043).
- **[Guess] 3 – doctor severity.** Unavailable skill = `warn` (module still works, doctor
  exits 0); listing a network skill = `ok`. The task doesn't say; `fail` would make doctor
  exit 1 on a Mac that simply doesn't want `yt-dlp`.
- **[Guess] 4 – the task's `sandbox-exec` idea** is not implemented (task marks it as the
  sandboxing decision's material).
- **Hosts on unavailable/disabled modules** are still listed in `module list` (`network`
  covers every declared skill) but doctor lists network lines only for available skills of
  enabled modules – that is what enabling allows.
- Release (0.1.4) is a separate release task, not part of this change.

## Review decisions

- Guess 3 approved: an unavailable skill is a doctor `warn` (owner, 2026-12-11).
- Guess 1 approved: hosts are compared as ordered lists, so a reorder alone fails the run (owner, 2026-12-11).
- Branch `044-skill-network-and-requirements`, its own PR; stacked on `043-skill-check-at-planning`
  because it uses the planner's `SkillLookup` from 043 (owner asked for per-task branches, in
  order when not parallel).

## Implementation notes

Details settled while implementing; no step or interface in the plan changed in substance.

- Step 6 says an empty `network` must render exactly as before. The hidden `plan:data` line is
  part of the hashed text, so the data line also leaves out an empty `network` key (otherwise
  every plan written before 044 and still awaiting approval would fail its hash). Golden test:
  `test_a_plan_without_hosts_renders_as_before_044`.
- `ModuleReport.unavailable` holds `UnavailableSkill(name, missing)` (with a `reason`
  property) instead of `(name, reason)` tuples, so doctor can build the `brew install` hint.
- `ModuleStatus.unavailable` is a `dict` (skill → reason) rather than a list of strings;
  `status_of(report)` builds `ModuleStatus` once for `module list` and `status.json`.
- A new fake module `tests/fake_module_net` (an available network skill and one needing a
  missing tool) drives the `module list` tests.
