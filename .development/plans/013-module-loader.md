# Plan 013: Module loader and skill registry

## Summary

Add the Phase 1 module loader and skill registry (`module-contract.md`, Lifecycle steps 2-4 and 6-7). `discover()` is a thin adapter over the `claudechestra.modules` entry point group. `load_modules(...)` takes a list of `EntryPoint`s. For each one it imports the module object, reads `claudechestra.toml` from the module's package, checks the core version range (pre-releases allowed), imports and checks the skills, checks system requirements, and merges and validates settings. It returns a `LoadReport` with one entry per module (`enabled | disabled | invalid` plus problems). `SkillRegistry` is built from that report and exposes only enabled skills to the planner and runner. One broken module never raises out of `load_modules`.

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-013` on branch `013-module-loader`, branched from `origin/develop` (001-006 merged). Other agents are working on 007-012 in parallel.

## Decisions this plan proposes (need approval)

1. **Module object = `ModuleRef`** (task's recommendation). A frozen dataclass exported as `claudechestra.ModuleRef`:
   ```python
   @dataclass(frozen=True)
   class ModuleRef:
       package: str  # import name holding claudechestra.toml
       settings_model: type[BaseModel] | None = None  # validates merged settings
   ```
   It is defined in `src/claudechestra/interfaces.py`, because that file holds the contract modules code against, and loader.py would otherwise need to import it back. It is re-exported from `claudechestra/__init__.py`. The entry point value must resolve to a `ModuleRef` instance; anything else marks the module invalid.
2. **Manifest is read with `importlib.resources.files(ref.package) / "claudechestra.toml"`.** The loader only cares that the file sits inside the package. See open question 1 for where module repos keep the file.
3. **Settings model declared on `ModuleRef.settings_model`.** If the module declares none, the merged dict is wrapped in a core `RawSettings(BaseModel)` (`extra="allow"`, frozen), so `SkillContext.settings` is always a `BaseModel`. **[Guess]**
4. **Skill entries are classes instantiated with no arguments.** If the attribute is not a class, the object is used as is. **[Guess]**
5. **The Skill check is done by hand, not with `@runtime_checkable`**, so problems read clearly and types are checked. `name`/`description` must be `str`. `risk` must be in `Risk`. `inputs` must be a `BaseModel` subclass whose `model_json_schema()` succeeds (the "check its input schema" step of the spec). `preview` and `run` must be callable.
6. **State for installed but not enabled modules.** A module not listed in `enabled_modules` gets state `disabled` with the problem `"not listed in enabled_modules"`. A module with missing tools gets `disabled` with `"missing system tool: <tool>"`. Both reasons are listed when both apply. **[Guess]** (keeps the three states from the task, and doctor tells the cases apart by message)
7. **`env` is injected.** The signature becomes `load_modules(entry_points, core_version, config, *, env, which=shutil.which)`, because `merge_module_settings` needs env and tests must not read `os.environ`. The caller (task 017) passes `os.environ`. This is a small deviation from the task signature.
8. **`[provides]` is parsed and ignored.** Provides-only modules load with no skills (interface replacement is out of scope). **[Guess]**
9. **Discovery is sorted by entry point name**, so "the second module with a duplicate id" is deterministic.

## Steps

1. **Fake module package.** `tests/fake_module/` (static, reused by task 018):
   - `__init__.py`: `module = ModuleRef(package="tests.fake_module", settings_model=FakeSettings)`
   - `settings.py`: `FakeSettings(greeting: str = "hi", repeat: int = 1)`
   - `claudechestra.toml`: id `fake`, `core = ">=0.1,<0.2"`, `[requirements] system = ["fake-tool"]`, `[settings] greeting = "hi"`, skill `echo` → `tests.fake_module.skills:Echo` (`write`)
   - `skills.py`: `Echo` (`name = "fake.echo"`, writes a small file in `run`, pure `preview`)

   Invalid variants are built per test with a `make_module(tmp_path, monkeypatch, *, manifest, skills_src, init_src)` helper in `tests/modules/modpkg.py`. It writes a uniquely named package into `tmp_path` and prepends it with `monkeypatch.syspath_prepend`, then returns an `EntryPoint(name, value, group)`. This replaces the task's static `tests/fake_module_bad_*/` dirs: each variant differs only in a line or two of TOML/Python, so a builder avoids a pile of near-identical directories. Unique package names avoid `sys.modules` cache clashes. **(Deviation from the task layout, please confirm.)**
2. **`ModuleRef` + re-export**, tests first (`ModuleRef` is frozen, importable as `claudechestra.ModuleRef`).
3. **Happy path**, tests first: the fake module loads `enabled`, `fake.echo` is in `registry.enabled_skills()`, and the settings come back as `FakeSettings` with config/env overrides applied.
4. **Core version check**, tests first: `0.1.0.dev0` satisfies `>=0.1,<0.2` (pre-release allowed); `0.2.0` → `invalid`, problem names both the range and the core version.
5. **Identity and skill checks**, tests first: entry point name ≠ `module.id` → invalid; skill name without prefix / wrong prefix → invalid; risk mismatch → invalid; `inputs` not a BaseModel → invalid; entry value not a `ModuleRef` → invalid.
6. **Robustness**, tests first: import error in the module package, import error in a skill entry, missing `claudechestra.toml`, malformed manifest (`ManifestError` text carried into problems), settings model rejecting the merged settings. Each gives `invalid`, the other modules still load, and nothing raises.
7. **Duplicates**, tests first: two entry points resolving to modules with the same id → the second is `invalid` ("module id 'fake' already loaded"). A registry-wide skill-name uniqueness check is kept as a guard too. It is only reachable through duplicate ids, because names are `<id>.<name>` and the manifest already rejects duplicates within a module.
8. **Requirements**, tests first: injected `which` returning `None` → `disabled`, problem lists the tool, skills absent from `enabled_skills()`.
9. **Enable**, tests first: a valid module not in `enabled_modules` → `disabled`, skills hidden, `get()` raises `UnknownSkillError`. An id in `enabled_modules` that is not installed → report-level problem `"enabled module 'x' is not installed"`.
10. **Registry**, tests first: `get(name)` returns enabled skills only; `UnknownSkillError` for unknown or disabled names; `settings_for(skill_name)` returns the module's settings model.
11. **`discover()`**: one test that it returns a list of `EntryPoint`s in group `claudechestra.modules`, sorted (core registers none itself, so likely empty).
12. Update `claudechestra/modules/__init__.py` exports, run `make check` and coverage, commit, push, open the PR.

## Files touched

New:
- `src/claudechestra/modules/loader.py`
  - `ENTRY_POINT_GROUP = "claudechestra.modules"`, `MANIFEST_FILE = "claudechestra.toml"`
  - `discover() -> list[EntryPoint]`
  - `ModuleState = Literal["enabled", "disabled", "invalid"]`
  - `@dataclass(frozen=True) ModuleReport`: `id: str`, `version: str | None`, `state: ModuleState`, `problems: tuple[str, ...]`, `skills: tuple[Skill, ...]` (empty when invalid), `settings: BaseModel | None`
  - `@dataclass(frozen=True) LoadReport`: `modules: tuple[ModuleReport, ...]`, `problems: tuple[str, ...]` (report-level, e.g. enabled but not installed)
  - `RawSettings(BaseModel)`: fallback settings model
  - `load_modules(entry_points, core_version, config, *, env, which=shutil.which) -> LoadReport`. Each module is handled by a private `_load_one` wrapped in `except Exception` → `invalid` with `"<ExcType>: <msg>"`. Small private check functions: `_check_core`, `_check_skill`, `_missing_tools`, `_settings`.
- `src/claudechestra/modules/registry.py`
  - `class UnknownSkillError(KeyError)`
  - `class SkillRegistry`: `__init__(report: LoadReport)`, `enabled_skills() -> list[Skill]`, `get(name) -> Skill`, `settings_for(skill_name) -> BaseModel`
- `tests/fake_module/{__init__,settings,skills}.py`, `tests/fake_module/claudechestra.toml`
- `tests/modules/modpkg.py` (variant builder), `tests/modules/test_loader.py`, `tests/modules/test_registry.py`

Changed:
- `src/claudechestra/interfaces.py`: add `ModuleRef`
- `src/claudechestra/__init__.py`: re-export `ModuleRef`
- `src/claudechestra/modules/__init__.py`: export loader and registry names, update docstring

No new dependencies (`packaging` is already a dependency). The test package must ship `claudechestra.toml` as package data. Under pytest `tests/` is imported from the source tree, so `importlib.resources` finds it with no build config.

## Tests first (summary)

All tests use real `EntryPoint` objects and real packages on `sys.path`, with no `unittest.mock`. `which` is injected as a plain function (`lambda tool: None` / a dict lookup). `env` is a dict. `CoreConfig` is built directly (`CoreConfig(vault=tmp_path, enabled_modules=["fake"], modules={...})`). No markers needed: nothing calls a system tool or the API.

| Test | Asserts |
|---|---|
| `test_fake_module_loads_enabled` | state `enabled`, version, `fake.echo` in `enabled_skills()` |
| `test_settings_merge_and_validate` | manifest default → config override → env override, typed by `FakeSettings` |
| `test_settings_without_model_are_raw` | `RawSettings` carries the merged dict |
| `test_invalid_settings_marks_invalid` | settings model error → invalid, message includes the field |
| `test_prerelease_core_satisfies_range` | `0.1.0.dev0` ok for `>=0.1,<0.2` |
| `test_core_out_of_range_is_invalid` | `0.2.0` → invalid, clear reason |
| `test_entry_point_name_must_match_id` | invalid |
| `test_entry_point_not_module_ref` | invalid |
| `test_skill_without_prefix_is_invalid` / `test_skill_risk_mismatch_is_invalid` / `test_skill_inputs_not_model_is_invalid` | invalid, reason names the skill |
| `test_import_error_in_package` / `test_import_error_in_skill` / `test_missing_manifest` / `test_bad_manifest` | invalid; another good module in the same call still enabled; no exception |
| `test_duplicate_module_id_second_invalid` | first enabled, second invalid |
| `test_missing_system_tool_disables` | disabled, tool named, skills hidden |
| `test_not_enabled_is_hidden` | disabled "not listed in enabled_modules", `get` raises |
| `test_enabled_but_not_installed_reported` | report-level problem |
| registry tests | `get`, `UnknownSkillError`, `settings_for` |
| `test_discover_returns_sorted_entry_points` | list of `EntryPoint`, group filter |
| `test_module_ref_exported` | `claudechestra.ModuleRef` is frozen |

## Spec updates (proposed; not edited in this worktree)

`specs/` lives outside the repo (`/Users/skvoter/code/claudechestra/specs`), so these are proposals for the owner to apply or approve:

- `module-contract.md`, **Entry point**: the object behind the entry point is `claudechestra.ModuleRef(package="claudechestra_<domain>", settings_model=<Settings>)`. The entry point name must equal `[module].id`.
- `module-contract.md`, **Repo layout / Manifest**: where `claudechestra.toml` lives (see open question 1) and how it ends up in the wheel.
- `module-contract.md`, **Skills**: the `entry` is a class instantiated with no arguments. Its `name` must be `<id>.<manifest name>` and its `risk` must equal the manifest's.
- `module-contract.md`, **Lifecycle 3/4/7**: validation failure → module `invalid` and skipped (never stops the daemon). Missing requirements or not enabled → `disabled`. Core pre-releases count as inside the range.
- `core.md`, Versioning line: "pre-releases of core satisfy a module's range".

## Risks and [Guess]es

- **[Guess]** `RawSettings` fallback when a module declares no settings model.
- **[Guess]** Skill classes take no constructor arguments.
- **[Guess]** "Not enabled" is reported as `disabled` with a reason, not as a fourth state.
- **[Guess]** `[provides]` is ignored for now.
- **Catching `Exception` around each module**: a module whose import calls `sys.exit` or raises `KeyboardInterrupt` still escapes (BaseException). That is intended: we don't swallow interrupts. A module can also have import-time side effects. This is the documented trust model (`safety.md`), not something the loader can fix.
- **`sys.modules` state in tests**: variants use unique package names, and `monkeypatch.syspath_prepend` cleans `sys.path`. Imported variant modules stay in `sys.modules` for the session, which is harmless with unique names.
- **Parallel tasks**: 010 (runner) expects to resolve skills "from the registry (tests pass a dict)", and 012 takes a `skills_provider`. `SkillRegistry.get`/`enabled_skills` should fit both; wiring is task 017. `interfaces.py` may also be edited by 007-012, but the `ModuleRef` addition is self-contained, so conflicts should be trivial.
- **Version source**: `core_version` is passed in (the caller uses `claudechestra.__version__`), so tests don't depend on the installed version.

## Review decisions (owner, approved)

1. The manifest lives inside the package: `src/claudechestra_<domain>/claudechestra.toml`. No `force-include` is needed, and editable installs work.
2. `ModuleRef` is defined in `interfaces.py` and re-exported as `claudechestra.ModuleRef`. Keep the addition small and self-contained (012 also edits `interfaces.py`).
3. Broken fake modules are generated in `tmp_path` by a helper. There are no static `tests/fake_module_bad_*/` dirs.
4. The `env` keyword on `load_modules` is accepted.
5. All [Guess] items above are accepted.
6. Implementation note found while coding: `SpecifierSet(">=0.1").contains("0.1.0.dev0", prereleases=True)` is False, because a dev release sorts *before* its release. So the core version is compared by its release part (`Version(core).base_version`, e.g. `0.1.0`). A pre-release of core therefore counts as its release, and `0.2.0.dev0` is outside `<0.2`. The behaviour is the one the task asked for.
7. The registry-wide skill-name uniqueness guard is dropped. Skill names are `<id>.<name>`, duplicates within a module are rejected by the manifest, and duplicate ids are rejected by the loader, so the guard would be dead code.
8. `ModuleRef` is a frozen pydantic model, not a dataclass. `interfaces.py` already imports `BaseModel`/`ConfigDict`, so the addition is one appended class with no import changes, which keeps a merge with 012 trivial.
9. The tmp-package builder is a `make_module` fixture in `tests/modules/conftest.py` (not `tests/modules/modpkg.py`), so tests don't import fixtures by hand.
10. Spec edits are applied to `specs/module-contract.md` and `specs/core.md` with small targeted edits.
