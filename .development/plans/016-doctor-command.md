# Plan 016: `claudechestra doctor`

## Summary

Add `claudechestra doctor` (`specs/core.md` CLI). It checks, in order: `git` on PATH, the config file, the Anthropic API key in the Keychain, the vault clone, the input/output folders, and the installed modules (via `load_modules` → `LoadReport`). It prints one line per check (✓ ok / ! warning / ✗ failure) with a hint under each non-ok line, and exits 0 when nothing failed, 1 otherwise. `--json` prints the same results as a JSON list.

Each check is a small function that takes its dependencies as arguments and returns `CheckResult`s. A `run_checks(deps)` function runs them in order. The CLI only builds the dependencies (or takes injected ones), calls `run_checks`, renders and sets the exit code. Doctor never fixes anything and never touches the network.

Work happens in the worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-016` on branch `016-doctor-command`, branched from `origin/develop` (004, 006, 007, 013 merged). Other agents work on 010, 014 and 019 at the same time. None of those tasks touches `cli.py` or the vault git adapter's rebase check.

## Review outcome (approved with changes)

The owner approved the plan with these changes; they override the decisions below where they differ:

1. Modules: enabled but missing a system tool → ✗ naming the tool. **Changed:** installed but not listed in `enabled_modules` → ✓ with `(not enabled)` in the detail. Invalid → ✗; enabled but not installed → ✗; no modules at all → !.
2. **Changed:** a rebase in progress → ! (warning), hint says the daemon aborts stale rebases on startup.
3. No `--config` option yet (wait for 017).
4. Requiring an upstream branch, not just a remote, is accepted.
5. **New check** `read roots`: ✗ when any `allowed_inputs` entry (paths resolved) equals the vault, is inside it, or contains it; task 010's `LocalRunner` refuses to start in that case. One test per overlap case, plus a no-overlap ok case. Runs after the config check, needs no git.
6. `ctx.obj` / `DoctorDeps` injection, the `VaultSync.rebase_in_progress()` rename (kept minimal: 019 edits `vault/git.py` too) and the other [Guess]es are accepted.

## Decisions this plan proposed

1. **`CheckResult` has a status, not a bool.** The task sketches `CheckResult(name, ok, detail, hint)`, but it also asks for warnings (STOP.md, missing folders). So:
   ```python
   Status = Literal["ok", "warn", "fail"]

   @dataclass(frozen=True)
   class CheckResult:
       name: str            # e.g. "config", "vault: remote", "module fake"
       status: Status
       detail: str          # what was found; never contains secret values
       hint: str | None = None   # what to do about it
   ```
2. **Checks that need the config are skipped when the config fails.** Vault, folders and modules all need `CoreConfig`. If the config is missing or invalid, doctor reports that one ✗ and does not print lines for the skipped checks. The vault git sub-checks are also skipped when `git` is not on PATH. **[Guess]**
3. **Dependency injection through Click's `ctx.obj`.** `doctor.py` defines
   ```python
   @dataclass(frozen=True)
   class DoctorDeps:
       config_path: Path
       home: Path
       secrets: SecretStore
       entry_points: Sequence[EntryPoint]
       env: Mapping[str, str]
       which: Which = shutil.which
       core_version: str = __version__

       @classmethod
       def from_environment(cls) -> "DoctorDeps": ...  # Path.home(), default_config_path, KeyringSecretStore(), discover(), os.environ
   ```
   The `doctor` command uses `ctx.obj` if it is a `DoctorDeps`, and `DoctorDeps.from_environment()` otherwise. Tests call `CliRunner().invoke(app, ["doctor"], obj=deps)`. This is the task's "composition function takes overrides" without inventing the daemon composition root early. Task 017's `build_daemon(config, overrides)` can reuse or replace `from_environment` later. `cli.py` stays a typer app; nothing else in it changes.
4. **Module states map to statuses** **[Guess]**:
   - `enabled` → ✓ `module <id> <version>: enabled`.
   - `disabled` with a `missing system tool: …` reason → ✗, detail lists the reasons, hint `install <tool> (e.g. brew install <tool>)`. The owner listed it in the config or installed it, and it cannot run.
   - `disabled` only because it is `not listed in enabled_modules` → !, hint `add "<id>" to enabled_modules in <config path>`.
   - `invalid` → ✗ with all problems (e.g. `requires core >=0.2, running 0.1.0.dev0`).
   - Each `LoadReport.problems` entry (an enabled module that is not installed) → ✗ with hint `claudechestra module add …`.
   - No modules installed and none enabled → one ! line `no modules installed`.
5. **Vault checks**, each its own `CheckResult` so failures are precise:
   - `vault: path`: `config.vault` exists and is a directory, else ✗ (later vault checks skipped).
   - `vault: git repo`: `git rev-parse --show-toplevel` succeeds and resolves to the vault path itself (a folder inside some other repo does not count), else ✗.
   - `vault: remote`: at least one remote and the current branch has an upstream (`git rev-parse --abbrev-ref @{u}`), because `VaultSync.pull/push` run plain `git pull`/`git push`. Else ✗. Doctor does not contact the remote. **[Guess]** for the upstream part.
   - `vault: layout`: `Agent/Inbox`, `Agent/Tasks`, `Agent/Logs` exist; missing ones listed in one ✗ with a `mkdir -p` hint.
   - `vault: rebase`: a rebase in progress → ✗ with hint `git -C <vault> rebase --abort`. **[Guess]** ✗ rather than ! (the daemon aborts stale rebases on startup per 017, but a rebase present while the owner is debugging is worth stopping on).
   - `vault: kill switch`: `Agent/STOP.md` present → ! `poller is paused`, hint `delete Agent/STOP.md to resume`; absent → ✓.
   All git calls go through the existing `run_git` (timeout, no credential prompt). `subprocess.TimeoutExpired` / `OSError` become a ✗ for that check.
6. **Reuse the rebase detection from `VaultSync`.** Rename `VaultSync._rebase_in_progress` to a public `rebase_in_progress()` and use it from doctor, so the "which git paths mean a rebase" knowledge has one source. Existing tests keep passing; one call site inside `vault/git.py` changes.
7. **API key check**: `secrets.get(ANTHROPIC_API_KEY)`. Present → ✓ `anthropic_api_key found in Keychain` (value never printed, no length, no prefix). Missing → ✗ with both commands from the README (`uv run keyring set claudechestra anthropic_api_key` / `security add-generic-password -s claudechestra -a anthropic_api_key -w`). An exception from the store (e.g. no keyring backend) → ✗ with the exception type and message.
8. **Folders**: `output_root` and each `allowed_inputs` entry: missing → ! (one line per path) with a `mkdir -p` hint; present → ✓. Not ✗, per the task.
9. **`--json`** **[Guess]** (from the task): prints `[{"name", "status", "detail", "hint"}, ...]` and the same exit code. Text output is the default.
10. **Text format**:
    ```
    ✓ git: /usr/bin/git
    ✓ config: ~/.config/claudechestra/config.toml
    ✗ anthropic api key: not found in Keychain
        hint: uv run keyring set claudechestra anthropic_api_key
    ! vault: kill switch: Agent/STOP.md present, poller is paused
        hint: delete Agent/STOP.md to resume
    ...
    1 failure, 1 warning
    ```

## Steps

Each step: write the tests, run them and see them fail for the right reason, implement, `make check`.

1. **`CheckResult`, rendering, exit code.** `render_text(results) -> str`, `render_json(results) -> str`, `exit_code(results) -> int` in `doctor.py`.
2. **`check_git(which)`.**
3. **`check_config(path, home) -> tuple[CheckResult, CoreConfig | None]`**, wrapping `load_config` and `ConfigError`.
4. **`check_api_key(secrets)`.**
5. **`VaultSync.rebase_in_progress()` made public** (rename only; existing `tests/vault/test_git.py` covers it, plus one direct test).
6. **`check_vault(vault) -> list[CheckResult]`** (decision 5).
7. **`check_folders(config) -> list[CheckResult]`.**
8. **`check_modules(report, config_path) -> list[CheckResult]`** (decision 4).
9. **`DoctorDeps` and `run_checks(deps) -> list[CheckResult]`**: order and skipping (decision 2), loads modules with `load_modules(deps.entry_points, deps.core_version, config, env=deps.env, which=deps.which)`.
10. **CLI `doctor` command** with `--json`, using `ctx.obj` (decision 3).
11. **Docs**: README section "Troubleshooting: `claudechestra doctor`" (what it checks, symbols, exit code, `--json`); update the intro line that says only `--version` exists. Spec edit (below).

## Files touched

New:
- `src/claudechestra/doctor.py`: `Status`, `CheckResult`, `DoctorDeps`, `check_git`, `check_config`, `check_api_key`, `check_vault`, `check_folders`, `check_modules`, `run_checks`, `render_text`, `render_json`, `exit_code`.
- `tests/test_doctor.py`.

Changed:
- `src/claudechestra/cli.py`: add `doctor` command (`--json`).
- `src/claudechestra/vault/git.py`: `_rebase_in_progress` → public `rebase_in_progress`.
- `tests/test_cli.py`: doctor CLI tests.
- `tests/vault/test_git.py`: one test calling `rebase_in_progress()` directly (if not already covered through the public name).
- `README.md`: doctor docs.

No new dependencies.

## Tests first

All in `tests/test_doctor.py` unless noted. Fakes: `FakeSecretStore` from `tests/fakes.py`, a small inline raising secret store, a `which` built from a dict, the static `tests/fake_module` entry point (`fake`, requires `fake-tool`), `ModuleFactory`/`make_module` from `tests/modules/conftest.py` for an invalid module (moved or imported as needed, see risk 3), and the existing `vaults` fixture (real git: bare remote + clones in `tmp_path`, isolated git config). No `unittest.mock`.

A helper `healthy_setup(tmp_path, vaults)` writes a config TOML (vault = `vaults.mac` with `Agent/Inbox`, `Agent/Logs` added, `output_root` and `allowed_inputs` as existing tmp dirs, `enabled_modules = ["fake"]`) and returns `DoctorDeps` with a key in the fake secret store and `which` finding `git` (real path) and `fake-tool`.

- Rendering: ✓/!/✗ symbols, hint line only when set, summary line; `render_json` round-trips through `json.loads`; `exit_code` is 0 with only ok/warn, 1 with any fail.
- `check_git`: found → ok with the path; missing → fail with an install hint.
- `check_config`: valid → ok + config; missing file → fail, detail from `ConfigError` names the path; secret-looking key in the config → fail, the secret value is not in the output.
- `check_api_key`: present → ok and the value is not in detail/hint; missing → fail, hint names `keyring set claudechestra anthropic_api_key`; store raises → fail with the error.
- `check_vault` (real repos): healthy clone → all ok; path missing → single fail, rest skipped; plain directory → `git repo` fail; folder inside another repo → `git repo` fail; repo with no remote → `remote` fail; branch without upstream → `remote` fail; missing `Agent/Logs` → `layout` fail naming it; rebase in progress (real conflicting edits from `mac` and `phone`, `git pull --rebase` left stopped) → `rebase` fail with `rebase --abort` hint; `Agent/STOP.md` → `kill switch` warn.
- `check_folders`: existing → ok; missing output root / input → warn per path.
- `check_modules`: fake module enabled → ok; fake module with `fake-tool` missing → fail, detail contains `missing system tool: fake-tool` and `disabled`; installed but not in `enabled_modules` → warn with hint; invalid module (wrong core range) → fail with the problem; enabled but not installed → fail; nothing installed → warn.
- `run_checks`: healthy setup → all ok; config missing → only `git` and `config` (and API key) lines, no vault/module lines; STOP.md in the healthy setup → one warn, exit code 0.
- `tests/test_cli.py`: `doctor` with healthy injected deps → exit 0, every line starts with ✓, key value absent from output; missing key → exit 1, `✗` and the keyring hint in output; `--json` → valid JSON list with a `status` per check; `DoctorDeps.from_environment()` returns paths under `Path.home()` without reading the Keychain (the store is only queried in `check_api_key`).

No new markers: the git tests use the system `git` exactly like `tests/vault/test_git.py` already does in the default run.

## Spec updates

`specs/core.md`, CLI table, `doctor` row: add "prints ✓/!/✗ per check with hints; exit 1 on any ✗; `--json` [Guess]". Re-read right before a small Edit. Listed in the PR description since `specs/` is outside the repo.

## Risks and [Guess]es

- **[Guess]** decisions 2, 4, 5 (upstream required; rebase in progress is ✗), 9 (`--json`).
- **Risk 1: `ctx.obj` injection.** Typer passes `obj` through `CliRunner.invoke(..., obj=...)` to the root context, and subcommand contexts inherit it. If that turns out not to work with the current Typer version, fall back to `make_app(deps_factory)` and stop to update the plan.
- **Risk 2: macOS path aliases.** `tmp_path` is under `/private/var/...` while git may print `/var/...`; the `git repo` check compares `Path.resolve()` of both sides.
- **Risk 3: test helper location.** `ModuleFactory`/`make_module` live in `tests/modules/conftest.py`, which `tests/test_doctor.py` cannot use as a fixture. Plan: put the doctor module tests in `tests/test_doctor.py` and build the invalid module by importing `ModuleFactory` from `tests.modules.conftest` with `monkeypatch.syspath_prepend`. If that import reads badly, move `ModuleFactory` into `tests/modules/modpkg.py` (a pure move, no behaviour change).
- **Risk 4: merge overlap with 017**, which also edits `cli.py` and builds the real dependencies. 017 is not running now; the doctor command is a separate function, so the conflict is small.
- Keychain on the real machine: `from_environment` builds a `KeyringSecretStore` but never reads it until `check_api_key`, so constructing deps has no side effects.

## Open questions

1. Should a module that is **disabled only because of a missing system tool** be ✗ (exit 1, proposed) or ! ? And should a module installed but not listed in `enabled_modules` be ! (proposed) or plain ✓ with "not enabled"?
2. Should a rebase in progress be ✗ (proposed) or !, given that 017's startup aborts stale rebases?
3. Add a `--config PATH` option to `doctor` now, or wait until `run` (017) needs the same option? Proposed: wait, keep the default path only.
4. Is requiring an upstream branch (not just a remote) acceptable for the `vault: remote` check?
