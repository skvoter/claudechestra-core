# 044: Network hosts and system requirements per skill

## Context

`audio_mastering.download_track` (`claudechestra-audio-mastering` task 009) downloads a track from a YouTube or SoundCloud link with `yt-dlp`. On 2026-12-10 the owner decided it belongs in `audio_mastering`, that the module gets network access, and that core needs network rules for modules first (`../claudechestra-develop/specs/decisions.md`; vault Roadmap decisions 15 and 16). Two things are missing in core.

**1. Network.** No skill uses the network today, and nothing in a plan says whether a step will. `specs/safety.md` says "no network uploads in the MVP". The command helper (`runner/commands.py`) refuses network tools by name (`curl`, `wget`, `ssh`, `scp`, remote `rsync`), but any other tool can still open connections. Real sandboxing is an open decision (decisions.md question 10).

**2. System requirements are per module.** `[requirements].system` (`modules/manifest.py: Requirements`) is checked in `loader.py: _load_one`, and any missing tool disables the **whole** module. Requiring `yt-dlp` would disable `master_track` on a Mac that has `ffmpeg` but not `yt-dlp`. The owner's skill note asks that "if `yt-dlp` is missing, the skill loads disabled and `claudechestra doctor` says so".

What exists:
- `manifest.py`: `SkillEntry` (`name`, `entry`, `risk`) with `extra="forbid"`; `Requirements.system`.
- `loader.py`: `ModuleReport` (`state`, `problems`, `skills`), `which` injected.
- `models.py: Step` (`skill`, `inputs`, `outputs`, `commands`, `risk`); `plan_render.py` renders each step (Risk, Inputs, Outputs, Commands), and the approved plan's hash covers what is rendered.
- `planner/claude.py: _read_answer` builds `Step`s; `runner/local.py` checks each step before the run (skill enabled, risk equal both ways, inputs valid, and `check` after task 043).
- `doctor` and `module list` print module state and requirement ✓/✗.

## Reasoning

**Requirements per skill.** A new optional `[[skills]] requires = ["yt-dlp"]`. The module's `[requirements].system` keeps meaning "the module can't work without these". A skill whose own requirement is missing is **unavailable**: the module stays enabled, the planner doesn't see that skill, and the runner refuses a step for it. `doctor` and `module list` say which skill and which tool. Considered: one module per tool (rejected by the owner's decision 15), or optional tools checked at run time (the plan would offer a skill that can only fail).

**Network declared per skill, shown in the plan, refused when undeclared.**
- A new optional `[[skills]] network = ["youtube.com", "youtu.be", "soundcloud.com"]`: lowercase DNS names, no wildcards, no IPs or ports. A host covers its subdomains (`youtube.com` covers `www.youtube.com` and the CDN hosts under it); a tool that also reaches other domains (YouTube's `googlevideo.com`, SoundCloud's `sndcdn.com`) must list them, so the plan stays honest.
- `Step` gets `network: list[str]`, filled from the skill like `risk`; the plan renders `- **Network:** youtube.com, youtu.be` (or nothing when empty), so the owner approves the hosts, and the plan hash covers them.
- The runner refuses a step whose `network` differs from the skill's declaration (as it does for `risk`), and the run log records the hosts per step.
- **Enforcement without a sandbox.** Core can't stop a tool from connecting today. So this task makes it visible and approved, and keeps the existing name-based denylist. Actual blocking comes with the sandboxing decision (question 10); note that in `safety.md` plainly. [Guess] `sandbox-exec` on macOS could deny network for skills that declare none, but it is deprecated and is that decision's material, not this task's.
- **Owner opt-in.** A skill that declares network can only be planned if its module is in a new config list `network_modules` (default empty), so enabling a module never silently enables downloads. [Guess] `doctor` warns for an enabled module with network skills that isn't in the list, naming the skills.
- "No network **uploads**" stays: downloads only. The skill's description says so; core can't tell the two apart without a sandbox.

**Version.** Additive, ships in the next core release (0.1.4 together with 043 if that isn't released yet, else 0.1.5). A module using the new keys needs that core; an older core rejects the unknown keys and reports the module invalid with a clear message (extra keys are forbidden), which is the right failure.

## Implementation

- `manifest.py`: `SkillEntry.requires: list[str] = []`, `SkillEntry.network: list[Host] = []` with a `Host` type (validator: lowercase, `^[a-z0-9-]+(\.[a-z0-9-]+)+$`, no duplicates).
- `loader.py`: per-skill requirement check with the injected `which`; `ModuleReport` gets `unavailable: tuple[tuple[str, str], ...]` (skill name, reason); `skills` holds only available ones. The skill object exposes its declared hosts to planner and runner through the registry (`SkillLookup.network_for(name)` or a small `SkillInfo`; pick one, keep the `Skill` Protocol unchanged).
- `config.py`: `network_modules: list[str] = []`.
- Registry: skills of modules not in `network_modules` that declare network are left out of what the planner sees and refused by the runner ("network access not allowed for module …: add it to network_modules").
- `models.py: Step.network: list[str] = []` (default keeps old plans readable); `planner/claude.py` fills it; `plan_render.py` renders it; runner compares it and logs it.
- `doctor`, `module list` (and `--json`): unavailable skills with the missing tool; network skills and whether the module is in `network_modules`.
- Specs (companion PR, branch `core-044-skill-network`): `module-contract.md` (the two keys), `safety.md` (network rules, and that they are declarative until sandboxing), `core.md` (config key, plan field, doctor lines).
- README: `network_modules` in the config example.

### Tests to write first

- Manifest: `requires` and `network` parse; bad hosts (`*.x.com`, `1.2.3.4`, `x.com:443`, uppercase, duplicates) are refused with the field named.
- Loader (fake `which`, fake entry points): a missing skill requirement leaves the module enabled, the other skills available, and that skill listed as unavailable with the tool; a missing module requirement still disables the module.
- Registry/planner: a network skill is offered only when its module is in `network_modules`; the step carries the hosts; a skill without `network` gives `[]`.
- Plan render: the Network line appears only when non-empty; changing a step's hosts changes the plan hash.
- Runner: a step whose hosts differ from the skill's is refused before anything runs; a network skill of a module outside `network_modules` is refused; an unavailable skill is refused; the run log lists the hosts.
- Doctor: lines for an unavailable skill and for a network module not opted in; `--json` carries both.
- An old plan note without `network` still parses and runs (default `[]`).

## Acceptance criteria

- On a Mac without `yt-dlp`, `audio_mastering` stays enabled, `master_track` plans and runs, `download_track` is not offered, and `doctor` says "skill audio_mastering.download_track unavailable: missing system tool yt-dlp".
- With `yt-dlp` installed but `audio_mastering` not in `network_modules`, `download_track` is not offered and `doctor` says how to allow it.
- With both, a plan for a download shows the hosts; approval of a plan whose hosts were edited fails.
- `notes` and every existing test are unchanged in behaviour. `make check` passes. Specs updated as listed.
- Released in the next core release before `claudechestra-audio-mastering` task 009 starts.

## Out of scope

- Actually blocking network traffic (sandboxing, decision 10).
- Network for the planner or for core itself (git push and the Claude API are core's own).
- Per-skill settings; a planner tool to list folders.

## Open questions

1. **Opt-in list.** Is `network_modules` in the config the right gate, or is enabling the module enough, as decision 15 could be read? Recommended: the list. It costs one config line and keeps "enable a module" from meaning "let it reach the internet".
2. **CDN hosts.** Listing every host a tool contacts is honest but brittle (YouTube's CDNs change). Is a declaration of the main domains plus their known CDN domains enough, given nothing enforces it yet?
