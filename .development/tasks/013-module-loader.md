# 013 — Module loader and skill registry

## Context

Phase 1, "module loader: discover entry points, validate manifest and core version range, check skill names" (`../specs/module-contract.md`, Lifecycle steps 2-4 and 6-7). Depends on 003 (manifest), 004 (config, settings merge), 002 (`Skill`). Install (`module add`) and KB seeding are Phase 2.

## Reasoning

- Discovery is a thin adapter over `importlib.metadata.entry_points(group="claudechestra.modules")`; everything else takes a list of entry points, so tests build `EntryPoint` objects pointing at a fake module package in `tests/`, with no installing and no mocks.
- A module that fails requirements loads **disabled**, not broken; a module that fails validation is reported and skipped. One bad module never stops the daemon.

## Implementation

### Files

```
src/claudechestra/modules/loader.py
src/claudechestra/modules/registry.py
tests/modules/test_loader.py
tests/fake_module/                      # a minimal valid module package + manifest
tests/fake_module_bad_*/                # invalid variants
```

### Loader

- `discover() -> list[EntryPoint]` (adapter).
- `load_modules(entry_points, core_version, config, which=shutil.which) -> LoadReport`:
  1. Import each entry point's module object; locate `claudechestra.toml` (see open question) and `parse_manifest`.
  2. Check `core_version` against `manifest.module.core` with `packaging`, **allowing pre-releases** (core is `0.1.0.dev0`, which `>=0.1` rejects by default).
  3. Check that the entry point name equals `module.id`; import each skill entry; check it satisfies `Skill`, its `name` equals `<id>.<name>`, its `risk` matches the manifest, names are unique across modules.
  4. Requirements: `which(tool)` for each `system` entry; missing → module `disabled` with a reason.
  5. Settings: `merge_module_settings` (task 004), validated by the module's settings model if it declares one.
  6. Enabled = listed in `config.enabled_modules` and not disabled.
- `LoadReport`: per module `id, version, state (enabled|disabled|invalid), problems: list[str]` (feeds `doctor`, `module list` and the monitoring `status.json` later).

### Registry

- `SkillRegistry`: `enabled_skills() -> list[Skill]` (what the planner sees), `get(name) -> Skill` (only enabled; else `UnknownSkillError`), and the settings for a skill's module.

### Tests to write first

- Fake module loads, skill registered as `fake.echo`.
- Wrong core range → invalid with a clear reason; pre-release core satisfies `>=0.1,<0.2`.
- Missing system tool (inject `which` returning `None`) → disabled, skills not in `enabled_skills`.
- Duplicate skill names across two modules → second module invalid.
- Skill name without the module prefix, or risk mismatch → invalid.
- Module not in `enabled_modules` → loaded but its skills hidden from the planner.

## Acceptance criteria

- One broken module never raises out of `load_modules`.
- `make check` passes; PR into `develop`.

## Out of scope

- `claudechestra module add/list` (Phase 2), KB seeding (Phase 2), `[provides]` interface replacement (later).

## Open questions

- **Manifest location in installed packages** (raised in task 003). Recommend the module object be `claudechestra.ModuleRef(package="claudechestra_audio_mastering")` and the manifest be shipped inside the package (hatch `force-include` from repo root), read via `importlib.resources`. Update `module-contract.md` in this PR.
