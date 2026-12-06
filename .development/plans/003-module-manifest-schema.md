# Plan 003 — Module manifest schema (`claudechestra.toml`)

## Summary

Define the typed, frozen pydantic model for a module manifest and a pure parser `parse_manifest(text: str) -> Manifest`. Parsing uses stdlib `tomllib`. Every failure (bad TOML, wrong type, unknown table, broken rule) comes out as one `ManifestError` whose message lists each problem as `<field path>: <reason>`. Finding the file, importing entry points and checking the core version range are left to the loader (task 013).

## Steps

1. `uv add packaging` (runtime dependency, used for `SpecifierSet` and `Version`).
2. **Tests first**: write `tests/modules/__init__.py` and `tests/modules/test_manifest.py`, then run them and see `ModuleNotFoundError: claudechestra.modules`.
3. **Implement**: write `src/claudechestra/modules/__init__.py` (re-exports) and `src/claudechestra/modules/manifest.py`, until the tests pass.
4. Run `make check` and the coverage run, then commit (deps / tests+impl / plan), push and open a PR into `develop`.

## Files touched

New:
- `src/claudechestra/modules/__init__.py`: re-exports `Manifest`, `ManifestError` and `parse_manifest`.
- `src/claudechestra/modules/manifest.py`:
  - `IDENTIFIER = r"^[a-z][a-z0-9_]*$"`: one pattern for both the module `id` and skill names, since the loader joins them as `<id>.<name>`.
  - `ENTRY = r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$"`: matches `module.path:Attribute`.
  - `class ManifestError(ValueError)`.
  - Models: all use `ConfigDict(frozen=True, extra="forbid")`. This is the same config as `models._Model`, but I keep a local base so the code does not import a private name.
    - `ModuleInfo`: `id` (pattern `IDENTIFIER`), `name: str`, `version: str` (must parse as a PEP 440 `Version`), `core: str` (must parse as a `SpecifierSet`), `description: str`.
    - `Requirements`: `system: list[str] = []`.
    - `SkillEntry`: `name` (pattern `IDENTIFIER`), `entry` (pattern `ENTRY`), `risk: Risk` (from `claudechestra.models`).
    - `Provides`: `notifier`, `task_store` and `knowledge_base`, each `str | None = None`, each checked against `ENTRY`.
    - `Manifest`: `module: ModuleInfo`, `requirements: Requirements = Requirements()`, `settings: dict[str, Any] = {}`, `skills: list[SkillEntry] = []`, `provides: Provides | None = None`. A model validator checks that skill names are unique and that at least one skill or provided interface is declared.
  - `parse_manifest(text: str) -> Manifest`:
    - A `tomllib.TOMLDecodeError` becomes `ManifestError("invalid TOML: …")`.
    - A pydantic `ValidationError` becomes `ManifestError` with one line per error, formatted as `skills.1.entry: <msg>`. The path is joined from `loc`, and model-level errors use `<manifest>` as the path.
- `tests/modules/__init__.py`, `tests/modules/test_manifest.py`.

Changed: `pyproject.toml` and `uv.lock` (`packaging`).

## Tests first (`tests/modules/test_manifest.py`)

These are pure string-in tests with no fakes and no mocks. The TOML text is built from a small helper that changes the example manifest.

- The example from `module-contract.md` parses, and its fields come out correctly (`module.id == "audio"`, `skills[0].risk == "write"`, `settings["target_lufs"] == -14.0`, `requirements.system == ["ffmpeg"]`).
- A manifest with only `[provides]` (notifier) and no skills parses. A minimal manifest has no `[requirements]` or `[settings]`, so they take their defaults.
- The manifest is frozen: assigning to a field raises an error.
- Failing cases are parametrised. Each one asserts `ManifestError` and that the message contains the expected field path and reason:
  - Invalid TOML.
  - `[module]` is missing, which gives `module: Field required`.
  - `module.id` is uppercase or starts with a digit, which gives `module.id`.
  - `module.core = "not a spec"`, which gives `module.core`.
  - `module.version = "banana"`, which gives `module.version` (see [Guess]).
  - A skill name is invalid (`Master-Track`), which gives `skills.0.name`.
  - Two skill names are duplicated, which gives a message naming the duplicate.
  - The skill `entry` has no colon or a bad path, which gives `skills.0.entry`.
  - `provides.notifier` is malformed, which gives `provides.notifier`.
  - `risk = "nuke"`, which gives `skills.0.risk`.
  - There are no skills and no provides, which gives `at least one`.
  - The unknown top-level table `[skill]` gives `skill: Extra inputs are not permitted`.
  - An unknown key inside `[module]` is rejected.
- Several errors at once all appear in a single `ManifestError` message.

## Spec updates

None. The task follows the spec as written, and the open question about where the manifest lives belongs to task 013.

## Risks and `[Guess]`es

- `[Guess]` (spec) TOML via `tomllib` and the `[provides]` table, as already flagged in `module-contract.md` / `decisions.md`.
- `[Guess]` `module.version` is validated as a PEP 440 version. The task doesn't list this rule, but it is cheap because `packaging` is already being added, and it catches typos early. I can drop it if you'd rather not have it.
- `[Guess]` An empty `[provides]` table (with no keys set) does not count toward "at least one of skills or provides".
- `[Guess]` The `[[skills]]` entry `name` and the module `id` share one pattern, `[a-z][a-z0-9_]*`.
- `[Guess]` `settings` is not validated beyond "is a table". The values are typed by the module's own settings model at load time.
- `[Guess]` The attribute part of `entry` is one identifier (`pkg.mod:Attr`). Dotted attributes (`pkg.mod:Outer.Inner`) are rejected.

## Open questions

- Should a module be allowed to provide more than one interface, for example `notifier` plus `task_store`? The plan allows it, because nothing in the spec forbids it.
