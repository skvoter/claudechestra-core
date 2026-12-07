# 003 — Module manifest schema (`claudechestra.toml`)

## Context

Last Phase 0 item: the manifest schema every module ships (`../specs/module-contract.md`). The loader (task 013) reads and validates manifests; this task only defines the model and a pure parser.

Read first: `../specs/module-contract.md`, `../specs/core.md` (Versioning), task 002 (`Risk`).

## Reasoning

- A strict, typed manifest model makes bad modules fail early with clear errors, rather than deep in the loop.
- Keep parsing pure (`str -> Manifest`) so it's trivially testable. Finding the file is the loader's job.
- TOML via stdlib `tomllib` (`[Guess]` in decisions.md, no new dependency for parsing).

## Implementation

### Files

```
src/claudechestra/modules/__init__.py
src/claudechestra/modules/manifest.py
tests/modules/test_manifest.py
```

### Model

- `ModuleInfo`: `id` (lowercase, `[a-z][a-z0-9_]*`), `name`, `version`, `core` (version specifier string), `description`.
- `Requirements`: `system: list[str] = []`.
- `SkillEntry`: `name` (no module prefix in the file; the loader prefixes it with `<id>.`), `entry` (`module.path:Attr`), `risk: Risk`.
- `Provides` (`[Guess]` in spec): optional `notifier`, `task_store`, `knowledge_base` entry strings.
- `Manifest`: `module`, `requirements`, `settings: dict[str, Any]` (raw defaults; typed by the module's own settings model at load time), `skills: list[SkillEntry]`, `provides: Provides | None`.
- `parse_manifest(text: str) -> Manifest`; raises one `ManifestError` with a readable message (field path + reason).

### Validation rules

- `core` must parse as a `packaging` specifier (add `packaging` as a dependency). Checking it against the running core version is the loader's job.
- Skill names unique within the manifest; `[a-z][a-z0-9_]*`.
- `entry` strings match `module.path:Attribute`.
- At least one of `skills` or `provides` is present.

### Tests to write first

- The example manifest from `module-contract.md` parses.
- Each rule above has a failing case with a clear message.
- Unknown top-level tables are rejected (strict), so typos like `[skill]` surface.

## Acceptance criteria

- `parse_manifest` and models in place, pure, fully typed.
- `make check` passes; PR into `develop`.

## Out of scope

- Finding the manifest in an installed package, importing entry points, version range checks (task 013).

## Open questions

- **Where the manifest lives once installed.** `module-contract.md` puts `claudechestra.toml` at the repo root, but a wheel only contains the package. Recommend: keep it at the repo root and have module builds include it in the package (hatch `force-include`); the loader reads it with `importlib.resources`. Decide in task 013 and update `module-contract.md` there.
