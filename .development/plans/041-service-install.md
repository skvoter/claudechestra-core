# Plan 041 — `claudechestra service install` and `service uninstall`

## Summary

Replace the manual launchd steps (`sed` the template, `plutil`, `launchctl bootstrap`) with two commands:
- `claudechestra service install [--config PATH] [--force] [--print]`;
- `claudechestra service uninstall`.

The plist is generated in code with `plistlib`, so the code is its only source and the `deploy/` template goes. launchd runs `<installing Python> -m claudechestra run --config <absolute config>`.

Install:
- is gated on `doctor` (`--force` skips the gate);
- is idempotent, and never restarts an unchanged agent.

The plist builder and the install/uninstall logic are library functions taking an `AgentSpec`, so monitoring can reuse them later.

## How it fits the code (findings)

- **The runner seam exists.** `modules/install.py` has:
  - `CommandRunner` (Protocol, `run(argv) -> CommandOutput`);
  - `CommandOutput(exit_code, output)`;
  - `SubprocessRunner`: no shell, 600 s timeout, output cut to the last 50 lines, missing tool → 127.

  `tests/fakes.py` has `FakeCommandRunner`, which records argv and answers from a script in order. `service` reuses all of these.
- **The runner move touches imports.** mypy is `strict`, so it rejects implicit re-exports. Importing the moved names through `modules/install.py` would need a re-export shim. Instead:
  - every importer is updated: `cli.py`, `tests/fakes.py`, `tests/test_cli_module.py`;
  - the three `SubprocessRunner` tests move, with their bodies unchanged, from `tests/modules/test_install.py` to `tests/test_process.py`.

  This differs slightly from the task's "its tests unchanged": the test bodies are unchanged, but their file and imports move.
- **The CLI pattern.** `doctor`, `run` and `module` read a frozen deps dataclass from `ctx.obj`, or `from_environment()` when there is none. `--config` overrides `config_path` with `dataclasses.replace`. `service` follows the same pattern.
- **Doctor is reusable as is.** The gate is `run_checks(DoctorDeps)` plus `render_text`/`exit_code`, with no change to `doctor.py`.
- **The log path.** The daemon log is `home / LOG_FILE` (`daemon.py`), and it is not configurable from the config. The install message prints it.
- **Nothing installed on this Mac now.** `launchctl print gui/501/com.claudechestra.core` exits 113, and there is no plist in `~/Library/LaunchAgents`. The live check therefore replaces nothing; it re-checks this before it starts.

## Steps

1. **Move the runner to `src/claudechestra/process.py`** (the name settles open question 2).
   - Moves: `CommandOutput`, `CommandRunner`, `SubprocessRunner`, `TAIL_LINES`.
   - `SubprocessRunner(timeout_s=600)` keeps its default, so `module add` is unchanged.
   - `modules/install.py` keeps only the source parsing and `install_argv`.
   - Update the imports.
   - `make check` stays green; this is a pure move.
2. **`service.py`, the pure part.** `AgentSpec`, `agent_plist`, `core_agent`, `plist_bytes`, the `PATH` constant.
3. **`service.py`, install and uninstall.** `install_agent` / `uninstall_agent` over a `CommandRunner`, with outcomes.
4. **CLI.** A `service_app` group with `ServiceDeps`, `service install` and `service uninstall`.
5. **Integration test.** The real `launchctl`, a throwaway label, macOS only.
6. **Docs.**
   - Rewrite `deploy/README.md`, and delete `deploy/com.claudechestra.core.plist` and `tests/test_deploy.py`.
   - README "Running": one paragraph with the command.
   - CHANGELOG: an "Unreleased" entry.
7. **Specs** (`claudechestra-develop`, branch `core-041-service-install`, PR into `main`): `core.md`, `architecture.md`, `decisions.md`.
8. **Verify.** `make check`, coverage, `make test-integration`, and the live check (below).

## Files touched

New:
- `src/claudechestra/process.py`: `CommandOutput`, `CommandRunner`, `SubprocessRunner`, moved as is.
- `src/claudechestra/service.py`:
  - `LAUNCHD_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"`.
  - `CORE_LABEL = "com.claudechestra.core"`.
  - `LAUNCHD_LOG = Path("Library/Logs/claudechestra/launchd.log")`, relative to home.
  - `class AgentSpec(BaseModel, frozen=True)`: `label: str`, `program_arguments: list[str]`, `log_path: Path`.
  - `agent_plist(spec) -> dict[str, Any]`: the key comments of today's XML move into its docstring.
  - `plist_bytes(spec) -> bytes`: `plistlib.dumps(agent_plist(spec))`. Install and `--print` both use it, so "identical" means byte-identical.
  - `core_agent(python: Path, config: Path, home: Path) -> AgentSpec`. The config goes through `os.path.abspath`: absolute and normalised, symlinks kept. `python` is used as given.
  - `agents_dir(home) -> Path`: `home / "Library/LaunchAgents"`.
  - `InstallOutcome`, a frozen dataclass:
    - `action: Literal["installed", "updated", "loaded", "unchanged"]`;
    - `plist: Path`;
    - `error: str | None = None`.
  - `UninstallOutcome`, a frozen dataclass:
    - `action: Literal["removed", "not_installed"]`;
    - `plist: Path`;
    - `error: str | None = None`.
  - `install_agent(spec, agents_dir, uid, runner) -> InstallOutcome`.
  - `uninstall_agent(label, agents_dir, uid, runner) -> UninstallOutcome`.
  - Private argv helpers: `_print`, `_bootstrap`, `_bootout`. Each is a list starting with `"launchctl"`, with the target `gui/<uid>/<label>` or `gui/<uid> <plist>`.
- `tests/test_service.py`: the plist and state-machine tests.
- `tests/test_cli_service.py`: the CLI tests.
- `tests/test_process.py`: the moved `SubprocessRunner` tests.
- `tests/integration/test_launchd.py`, or `tests/test_launchd.py` with `pytestmark = integration`, following `test_packaging.py`, which lives in `tests/`. I'll use `tests/test_launchd.py`.

Changed:
- `src/claudechestra/modules/install.py`: the runner code is removed.
- `src/claudechestra/cli.py`:
  - imports from `process`;
  - `service_app = typer.Typer(help="Install the daemon as a launchd agent.", no_args_is_help=True)`;
  - `ServiceDeps` (frozen dataclass):
    - `doctor: DoctorDeps`, which carries `config_path` and `home`;
    - `runner: CommandRunner`;
    - `python: str`;
    - `uid: int`;
    - `from_environment()` uses `DoctorDeps.from_environment()`, `SubprocessRunner(timeout_s=60)`, `sys.executable` and `os.getuid()`.
  - `service install` and `service uninstall`.
- `tests/fakes.py`, `tests/test_cli_module.py`, `tests/modules/test_install.py`: imports only; the three runner tests leave `test_install.py`.
- `deploy/README.md` (rewritten), `README.md` ("Running"), `CHANGELOG.md` ("Unreleased").

Deleted:
- `deploy/com.claudechestra.core.plist`;
- `tests/test_deploy.py`. Its assertions move to `test_service.py`.

## Behaviour

**`install_agent`.** The plist path is `<agents_dir>/<label>.plist`.
1. It creates `agents_dir` and `log_path.parent` (`mkdir -p`).
2. Then `launchctl print gui/<uid>/<label>`: exit 0 means loaded.
3. Then, by the state of the plist and the agent:

| Plist on disk | Agent | Calls | Action |
|---|---|---|---|
| missing | not loaded | write, `bootstrap` | `installed` |
| missing | loaded (stale) | `bootout`, write, `bootstrap` | `installed` |
| identical bytes | loaded | none | `unchanged` |
| identical bytes | not loaded | `bootstrap` | `loaded` |
| different | loaded | `bootout`, write, `bootstrap` | `updated` |
| different | not loaded | write, `bootstrap` | `updated` |

Errors:
- `bootstrap` exits non-zero: `error` = its output, and the plist stays on disk.
- `bootout` exits non-zero: `error` = its output, nothing is written, and the old plist stays.

**`uninstall_agent`.**
1. It runs `launchctl print`.
2. If the agent is loaded, it runs `bootout`. If that fails, it returns `error` and keeps the plist.
3. It deletes the plist if it exists.
4. The action is `removed` if anything was loaded or on disk, otherwise `not_installed`.

**`service install`.**
1. The config is `--config` or the default, made absolute. A missing file → `claudechestra service install: config not found: <path>`, exit 1.
2. `--print`: echo `plist_bytes(core_agent(...))` and exit 0. It skips the doctor gate and makes no `launchctl` calls. [Guess]
3. Unless `--force`, `run_checks` runs. On any `✗` it prints `render_text(results)` and then `claudechestra service install: fix these first, or use --force`, and exits 1. Warnings don't block and are not printed.
4. `install_agent`. On `error`, it prints launchd's output and `launchctl refused the agent; plist left at <path>` to stderr, and exits 1.
5. Otherwise it prints one line by action:
   - installed: `Installed com.claudechestra.core: <plist>`;
   - updated: `Updated com.claudechestra.core and restarted it (the running cycle finished first): <plist>`;
   - loaded: `Loaded com.claudechestra.core: <plist>`;
   - unchanged: `com.claudechestra.core is already installed and loaded; nothing changed: <plist>`.

   Then the runs line, both logs (`core.log`, `launchd.log`), and these hints:
   - pause: create `Agent/STOP.md` in the vault;
   - restart after an upgrade: `launchctl kickstart -k gui/<uid>/com.claudechestra.core`;
   - uninstall: `claudechestra service uninstall`.

**`service uninstall`.** It prints `Removed com.claudechestra.core (<plist>)` or `com.claudechestra.core is not installed`, and exits 0. On `error`, it prints the output and exits 1.

## Tests first

`tests/test_service.py` (pure parts, `tmp_path`):
- `test_core_plist_keys` (from `test_deploy.py`):
  - `Label`;
  - `RunAtLoad is True`;
  - `KeepAlive == {"SuccessfulExit": False}`;
  - `ProcessType == "Background"`;
  - `ThrottleInterval == 60`;
  - no `ExitTimeOut`.
- `test_plist_path_finds_homebrew_tools` (from `test_deploy.py`): `PATH` split equals the same six folders.
- `test_core_program_arguments`: exactly `[python, "-m", "claudechestra", "run", "--config", <abs config>]`.
- `test_logs_go_to_launchd_log`: stdout and stderr both `<home>/Library/Logs/claudechestra/launchd.log`.
- `test_every_path_is_absolute`: `ProgramArguments[0]`, the config argument and both log paths.
- `test_plist_round_trips`: `plistlib.loads(plist_bytes(spec)) == agent_plist(spec)`.
- `test_relative_config_becomes_absolute` (`monkeypatch.chdir(tmp_path)`; `config=Path("cfg/../config.toml")` → `str(tmp_path / "config.toml")`).
- `test_python_symlink_not_resolved`:
  - `tmp_path/venv/bin/python` is a symlink to `sys.executable`;
  - `ProgramArguments[0]` is the link path, not its target.

`tests/test_service.py` (state machine; `FakeCommandRunner` and a `tmp_path` agents dir):
- `test_install_fresh`:
  - script: `print`→113, `bootstrap`→0;
  - the calls are `[print, bootstrap gui/501 <plist>]`;
  - the file equals `plist_bytes`;
  - the log folder exists;
  - the action is `installed`.
- `test_install_identical_and_loaded`:
  - the plist is pre-written with the same bytes;
  - `print`→0;
  - calls `[print]` only, and the file mtime is unchanged;
  - the action is `unchanged`.
- `test_install_identical_not_loaded`:
  - `print`→113, `bootstrap`→0;
  - calls `[print, bootstrap]`;
  - the action is `loaded`.
- `test_install_different_and_loaded`:
  - an old plist (other bytes) is on disk;
  - `print`→0, `bootout`→0, `bootstrap`→0;
  - calls in order `[print, bootout gui/501/<label>, bootstrap]`;
  - the file has the new bytes;
  - the action is `updated`.
  - The fake runner's script order proves the order of the calls. The write between them is checked by a runner whose `bootstrap` answer reads the file. That small fake lives in the test, still not a mock.
- `test_install_different_not_loaded`: no `bootout`.
- `test_install_missing_but_loaded`: `bootout` before the write.
- `test_install_bootstrap_failure`:
  - `bootstrap`→5 with "Bootstrap failed: 5: Input/output error";
  - `error` holds that text;
  - the plist stays.
- `test_install_bootout_failure`: the `error` is set, and the old plist bytes are unchanged.
- `test_uninstall_loaded`:
  - calls `[print, bootout]`;
  - the plist is gone;
  - the action is `removed`.
- `test_uninstall_plist_only` (not loaded, file present): calls `[print]`, the file is gone, `removed`.
- `test_uninstall_not_installed`: calls `[print]`, `not_installed`.
- `test_uninstall_bootout_failure`: the `error` is set, and the plist stays.
- `test_launchctl_argv_shape`: across all the scenarios above, every recorded argv is a `list` whose first item is `"launchctl"`. `test_no_shell.py` already scans `src`.

`tests/test_cli_service.py` (`CliRunner`; `ServiceDeps` with `healthy_deps(tmp_path, vaults)` from `test_doctor`, `FakeCommandRunner`, `uid=501`, `python="/venv/bin/python"`):
- `test_print_outputs_plist_and_calls_nothing`:
  - `plistlib.loads(output)` has the expected `ProgramArguments`;
  - the runner has no calls, and no plist exists.
- `test_install_doctor_failure_exits_one`:
  - deps with an empty `FakeSecretStore`;
  - exit 1, output has `✗ anthropic api key` and `--force`;
  - no runner calls, no plist.
- `test_install_force_skips_doctor`: same deps with `--force` → exit 0, `Installed`, plist written.
- `test_install_missing_config_exits_one`: `--config tmp/none.toml` → exit 1, `config not found`.
- `test_install_prints_paths_and_hints`:
  - the healthy path → exit 0;
  - the output names the plist, `core.log`, `kickstart -k gui/501/com.claudechestra.core` and `service uninstall`.
- `test_install_twice_reports_unchanged`: the second run, with `print`→0, says `nothing changed`.
- `test_install_bootstrap_failure_exits_one`: launchd's output is on stderr, and the exit is 1.
- `test_install_config_option_is_absolute`: with `monkeypatch.chdir` and a relative `--config`, the written plist's `--config` value is absolute.
- `test_uninstall_twice`:
  - the first run is `removed`, the second `not installed`;
  - both exit 0.
- `test_uninstall_failure_exits_one`.

Moves:
- `tests/test_process.py`: the three `SubprocessRunner` tests, unchanged.
- `tests/modules/test_install.py` keeps the rest.

`tests/test_launchd.py`:
- Markers:
  - `pytestmark = pytest.mark.integration`;
  - `skipif(sys.platform != "darwin")`;
  - `skipif(shutil.which("launchctl") is None)`.
- The test:
  1. Label `com.claudechestra.test-<uuid4 hex[:8]>`, program `["/usr/bin/true"]`, log in `tmp_path`.
  2. `install_agent` with the real `SubprocessRunner(timeout_s=60)`, `os.getuid()` and the agents dir `tmp_path/agents` → `installed`. `launchctl print` exits 0.
  3. A second `install_agent` → `unchanged`.
  4. `uninstall_agent` → `removed`. `launchctl print` is non-zero, and no plist is left.
  5. A `finally` boots the label out regardless, so a failed test leaves nothing loaded.

  It never uses `com.claudechestra.core`.

## Spec updates (`claudechestra-develop`)

- `core.md`:
  - CLI table rows for `service install [--config PATH] [--force] [--print]` and `service uninstall`;
  - layout: `service.py` (launchd agent plist and install), `process.py` (command runner), and `deploy/` as "launchd notes (README)".
- `architecture.md`, "Deployment": the plist is generated by `claudechestra service install`, with the same keys. `ProgramArguments` = the installing environment's Python, `-m claudechestra run --config <abs path>`.
- `decisions.md`, a "Decided 2026-12-11" entry:
  - the plist is generated;
  - `--config` is always passed;
  - a doctor gate with `--force`;
  - no restart of an unchanged agent;
  - the library functions are for monitoring's reuse;
  - the runner lives in `claudechestra.process`.

  In the setup entry, the "launchd still manual" point is updated to say core now has the command, and setup will call it after the release.

## Live check (acceptance)

Run from this checkout with `uv run claudechestra …`. Scratch files live in the session scratchpad, never the real vault.
1. **Re-check nothing is installed:** `launchctl print gui/$(id -u)/com.claudechestra.core` is non-zero, and there is no `~/Library/LaunchAgents/com.claudechestra.core.plist`. If either exists, stop and ask.
2. **Scratch setup.** Clone `claudechestra-vault-test` into the scratchpad. The scratch config has:
   - `vault` = that clone;
   - `output_root` and `state_dir` in the scratchpad, so the monitoring state is not touched;
   - `enabled_modules = ["notes"]`.
3. `service install --config <scratch> --print`.
4. `service install --config <scratch>` → `Installed`.
5. **Agent check:**
   - `launchctl print` shows `state = running`, and its arguments include `--config <scratch>`;
   - `core.log` shows a cycle.
6. A second `service install --config <scratch>` → `nothing changed`.
7. **Update path:** install with a copy of the scratch config at another path → `Updated`. This exercises `bootout` then `bootstrap` against a real running daemon; see risk 1.
8. `service uninstall` → `Removed`. `launchctl print` is non-zero, and there is no plist. A second `service uninstall` → `not installed`.
9. Remove the scratch clone.

Note: the daemon log is always `~/Library/Logs/claudechestra/core.log`, the same file you are tailing. The scratch daemon's cycles will appear there.

## Risks and [Guess]es

1. **A race between `bootout` and `bootstrap`.** `launchctl bootout` waits for the job to stop (up to `ExitTimeOut`, 20 s by default). If launchd still holds the service for a moment after, `bootstrap` can fail with "5: Input/output error". I'm not adding a wait loop up front (KISS). Step 7 of the live check exercises it on the real daemon. If it fails there, I'll stop and propose a short poll on `launchctl print`, with an injected sleep, before `bootstrap`.
2. **The Keychain ACL.** launchd runs the same Python binary as before (the venv's `python` → the uv-managed interpreter), so an earlier "Always Allow" should still apply. If macOS prompts during the live check, I'll note it in the PR.
3. **An ephemeral environment.** `sys.executable` from `uvx …` is a cached throwaway environment, and an agent installed from it breaks when the cache is cleaned. Not handled here, since the supported paths are a checkout and setup's install home. Noted in `deploy/README.md`.
4. **The entry repo's docs.** The by-hand step 7 seds `deploy/com.claudechestra.core.plist` from a core checkout. Once this ships in a core release, the file is gone from new checkouts. The quick start `curl`s the `v0.1.2` tag, so it keeps working. The entry-repo follow-up task (out of scope) must switch both to `service install`.
- [Guess] `--print` skips the doctor gate, because it changes nothing.
- [Guess] The config path is made absolute with `os.path.abspath`: normalised, symlinks not followed. A symlinked config stays re-pointable.
- [Guess] On success, doctor warnings are not printed; only a failure prints the doctor report.
- [Guess] launchctl calls time out after 60 s. `bootout` waits up to 20 s for the daemon to stop.
- [Guess], from the task: `--config` is always passed.

## Open questions for the reviewer

1. Open question 1 from the task: never restart an unchanged agent. I'm implementing the proposal (no restart; `kickstart -k` stays the documented way) unless you say otherwise.
2. Is it OK that the `SubprocessRunner` tests move to `tests/test_process.py`, with bodies unchanged and imports updated, instead of adding a re-export shim in `modules/install.py`?

## Revision 1 (after the live check): wait for launchd to drop the old agent

**What happened.** The live check (steps 1-6 passed) exercised the update path against the real daemon:
- `service install --config <scratch-b>` while the agent was running with `<scratch>`;
- `bootout` exited 0, but launchd still held the job: `state = SIGTERMed`, same pid;
- the immediate `bootstrap` failed with `Bootstrap failed: 5: Input/output error`;
- about 5 s later the job was gone, and re-running `service install` reported `Loaded` and started the daemon with the new config.

The integration test had already seen the same lag once with `/usr/bin/true`: `launchctl print` still exited 0 right after `bootout`. So risk 1 is real. Without a fix, every update of a running daemon fails the first time.

**Change.** After a successful `bootout`, both `install_agent` and `uninstall_agent` wait until `launchctl print` reports the agent gone:
- the poll runs every 0.5 s, at most 60 times (30 s: launchd's 20 s exit timeout plus margin);
- if the agent is still there after that, the result is an `error`: `launchd is still stopping <label> after 30 s; run the command again`;
  - install writes nothing;
  - uninstall keeps the plist.
- The wait is injected: `install_agent(..., sleep=time.sleep)` and `uninstall_agent(..., sleep=time.sleep)`. Unit tests pass a recording fake `sleep`, so nothing really waits and nothing is mocked.

**Tests first** (`tests/test_service.py`):
- update while loaded:
  - script `print`→0, `bootout`→0, `print`→0, `print`→0, `print`→113, `bootstrap`→0;
  - the plist is written only after the agent is gone, and `bootstrap` comes last;
  - `sleep` was called twice with 0.5.
- timeout: `print` stays 0 after `bootout` → `error` mentions "still stopping", the old plist is unchanged, there is no `bootstrap`, and `sleep` was called 60 times.
- uninstall while loaded waits the same way; on timeout the `error` is set and the plist is kept.
- The existing scripts gain the post-`bootout` `print`→113 answer.

**Other changes:**
- `tests/test_launchd.py`: the test-side `gone()` helper goes. `uninstall_agent` now returns only once the job is gone, so the test asserts `not loaded()` right away.
- `deploy/README.md`: the "Bootstrap failed: 5" note becomes "install and uninstall wait up to 30 s for a running daemon to stop".

**Live check, re-run of steps 7-8** against a running daemon:
- wait for a new `cycle 1 done` line after a marker;
- switch config → `Updated`, with no error, a new pid, `--config <scratch-b>` and a cycle in `core.log`;
- `service uninstall` while it runs → `Removed`, and `launchctl print` is non-zero right after.
