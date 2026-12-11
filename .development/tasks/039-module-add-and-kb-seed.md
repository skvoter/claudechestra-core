# 039 — `claudechestra module add`, `module list` and KB seeding

## Context

Phase 2 (`../claudechestra-develop/specs/roadmap.md`) needs three things: the first external module (`claudechestra-audio-mastering`), "`claudechestra module add` and `kb_seed` support in core", and the first end-to-end test. Today only the built-in `notes` module exists, discovered through core's own `claudechestra.modules` entry point. Core has no CLI command to install a module, and nothing copies a module's starter notes into the vault.

Specs:
- `specs/module-contract.md`, "Lifecycle in the core": install, discover, validate, doctor, **seed**, configure, enable.
- `specs/core.md` ("CLI"): `module add github:<owner>/<repo>` and `module list`.
- `specs/safety.md` ("Trust"): installing a module runs its code.

How the core runs today:
- The daemon and monitoring run from the core and monitoring checkouts with `uv run ... --config ~/.config/claudechestra/config.vault.toml`. Modules are discovered once at startup (`modules/loader.py: discover`, `load_modules`). `doctor` already reports an enabled module that isn't installed.
- `uv sync` (and so `make install`) is exact: it removes packages that aren't in `uv.lock`. `uv run` syncs inexactly and keeps them.
- The vault is changed only by the daemon, which commits as `agent:` and pushes (`vault/`). Anything else writing into the vault while the daemon runs risks git conflicts.

## Reasoning

**Where `kb_seed/` lives.** The contract draws `kb_seed/` at the repo root. A folder there is not in the wheel, so a module installed from a git URL would have no seed. Task 013 moved the manifest into the package for the same reason. **Chosen:** `src/claudechestra_<domain>/kb_seed/`, read with `importlib.resources`. Update the contract.

**Who seeds, and when.** Options:
- **A. `module add` copies the files into the vault.** The CLI would then write and commit in the vault behind the running daemon's back. Rejected.
- **B. The daemon seeds at startup**, for enabled modules, through its own vault writer, and commits `agent: seed KB/<id>/ from <module> <version>`. **Chosen.** All vault writes stay in the daemon.

**Seed only once.** "Only files that do not already exist" alone would recreate a starter note the owner deleted, every time the daemon starts. So core records what it has seeded in `<state_dir>/seeded.json` (module id → seeded paths) and copies only files that are both missing in the vault and not yet recorded. [Guess] A module upgrade that adds a new seed file seeds just that file.

**How `module add` installs.** Options:
- **A. `uv add` into core's `pyproject.toml`.** This edits a tracked file in the core repo. Rejected.
- **B. `uv pip install` into the environment the core runs in** (`--python sys.executable`). **Chosen.** It is lost on `make install`/`uv sync`. `doctor` already flags a missing enabled module, and `module add` says so in its output. A module manifest file in the state dir that `uv sync` cannot touch can come later (open question 1).

Accepted sources:
- `github:<owner>/<repo>[@<ref>]` → `git+https://github.com/<owner>/<repo>@<ref>`.
- `path:<dir>`, an editable install for local module development. [Guess] The spec has git URLs only; this adds local paths for development.

**Trust.** Installing runs the package's code (`specs/safety.md`). So `module add` prints the source and asks for confirmation; `--yes` skips the question. It never enables the module: the owner adds it to `enabled_modules` in the config. It prints the line to add and reminds the owner to restart the daemon.

## Implementation

### 1. `module add` and `module list` (`cli.py`, new `modules/install.py`)

- `modules/install.py`:
  - `parse_source(spec) -> InstallSource`: pure; `github:` or `path:`; raises `ValueError` on anything else. Owner and repo names must match `[A-Za-z0-9_.-]+`; the ref must contain no whitespace and must not start with `-`.
  - `install(source, runner)`: builds the `uv pip install --python <sys.executable> <target>` argv, `-e <dir>` for `path:`. It takes an injected `CommandRunner` Protocol with one method (`run(argv) -> (exit_code, output)`), so tests use a fake and never install anything.
- `claudechestra module add SOURCE [--yes]`:
  - Confirm.
  - Install.
  - Rediscover the entry points in a fresh subprocess (`claudechestra module list --json`). An already imported process won't see the new entry point.
  - Report the new module's id, version and validation status, plus the next steps: the `enabled_modules` line, `doctor`, and restarting the daemon.
  - Exit 1 if `uv` fails or the module is invalid.
- `claudechestra module list [--json] [--config PATH]`: one line per discovered module, with id, version, state (enabled, disabled, or invalid with reasons) and system requirements ✓/✗. It reuses `load_modules` and the doctor requirement check; nothing new decides validity.

### 2. Seeding (`modules/seed.py`, wired in `daemon.py`)

- `seed_files(package) -> dict[str, bytes]`: every file under `<package>/kb_seed/` (recursive, skipping hidden files), keyed by its relative POSIX path. A package without `kb_seed/` gives `{}`.
- `plan_seed(module_id, files, exists, already_seeded) -> list[str]`: pure. The `KB/<module_id>/<rel>` paths to write are those that are neither in the vault nor already recorded.
- `SeedLedger`: reads and writes `<state_dir>/seeded.json` atomically. A corrupt file is logged and treated as empty. [Guess] The worst case is re-seeding notes that are still missing.
- The daemon, at startup and after the module load, for each **enabled** module with seed files:
  - Write the planned files through the vault KB writer, but only inside `KB/<module_id>/`, so the existing scope rule applies.
  - Commit them in one `agent: seed KB/<id>/ from <name> <version>` commit and push with the normal sync.
  - Then record them in the ledger.
  - A failure is logged and never stops the daemon. Nothing is recorded, so the next start retries.
- Seeding emits one event (`module_seeded`, with module id and paths) on the existing event log, so monitoring can show it.

### Tests to write first

- `tests/modules/test_install.py`:
  - `parse_source` for `github:a/b`, `github:a/b@v0.1.0`, `path:../x`, and rejections (`github:a`, `http://…`, a ref starting with `-`, spaces).
  - The `install` argv for both kinds, with a fake runner.
  - A non-zero exit becomes an error carrying the output tail.
- `tests/test_cli.py`, with `CliRunner` and a fake runner injected through the CLI's dependency seam:
  - `module add` without `--yes` aborts on "n".
  - `module add` with `--yes` prints the enable hint.
  - `module list --json` lists `notes` as enabled with the test config.
- `tests/modules/test_seed.py`:
  - `seed_files` from a test package on `sys.path` (`tests/fixtures/seedmod/` with a nested `kb_seed/`); a package without one gives `{}`.
  - `plan_seed` skips existing and recorded files.
  - The ledger round-trips; a corrupt ledger counts as empty.
  - A write outside `KB/<id>/` is impossible because the paths are built from the module id.
- Daemon (`tests/test_daemon.py` or e2e, with a temp vault and a bare remote):
  - A start with an enabled seeding module commits the files once.
  - A second start commits nothing.
  - A seeded note the owner deleted stays deleted.
  - An owner-edited note is never overwritten.
  - A disabled module seeds nothing.

## Acceptance criteria

- `claudechestra module add path:../claudechestra-audio-mastering --yes` installs the module into core's venv, and `module list` shows `audio` (disabled until enabled in the config). This is checked once audio task 001 exists.
- `module add github:skvoter/claudechestra-audio-mastering` installs the same module from GitHub.
- With `audio` enabled, the next daemon start commits `KB/audio/…` starter notes to the test vault once. Restarting doesn't commit them again.
- Specs are updated in a companion PR in `claudechestra-develop` (branch `core-039-module-add-and-kb-seed`):
  - `module-contract.md`: `kb_seed/` inside the package, seeding by the daemon with the ledger, `path:` sources.
  - `core.md`: the CLI rows, seeding at startup and the `module_seeded` event.
  - `decisions.md`: the guesses.
- `make check` passes. Work in a separate git worktree (the real-vault daemon runs from this checkout).

## Out of scope

- `module remove` and `module upgrade` (use `uv pip uninstall` or `install -U` by hand).
- A registry or PyPI names.
- Keeping installed modules across `uv sync` (open question 1).
- Hot-reloading modules into a running daemon (restart it).
- `claudechestra new-module` (Phase 3).

## Open questions

1. **Surviving `make install`.** Installed modules disappear when core's venv is re-synced. Recommended: live with it in Phase 2, because `doctor` flags it. Later, `module add` records sources in `<state_dir>/modules.toml`, and a `module sync` reinstalls them.
2. **Do monitoring and core need the module in both venvs?** Monitoring reads module state from core's status file, not by importing modules. Recommended: core's venv only; confirm during the live check.
