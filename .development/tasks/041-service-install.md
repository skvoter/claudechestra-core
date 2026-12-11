# 041 — `claudechestra service install` and `service uninstall`

## Context

The daemon runs as a launchd user agent. Today, installing it is manual (`deploy/README.md`):
- `sed` the template `deploy/com.claudechestra.core.plist`, replacing `__HOME__` and `__CORE__` (the checkout);
- copy it to `~/Library/LaunchAgents/`;
- `plutil -lint`;
- `launchctl bootstrap gui/$(id -u) …`.

That has four problems:
- **The template is not in the wheel.** It sits at the repo root, so a core installed as a package (no checkout) has no template. The entry repo's `claudechestra-setup` (`skvoter/claudechestra`, task 003) installs core into `~/.local/share/claudechestra/`. Its docs fetch the plist from a GitHub tag with `curl`, which is a second copy of the plist's knowledge, and setup can't install the agent itself (entry repo task 003, open question 1).
- **The plist ignores `--config`.** It runs `claudechestra run` with the default config. A user with a config elsewhere must edit the plist by hand. The entry repo's live run on 2026-12-10 had to add `--config` with `plutil -insert`.
- **Mistakes are easy:** a wrong `__CORE__`, a forgotten `mkdir ~/Library/Logs/claudechestra`, a broken setup. A broken setup restarts the agent once a minute forever.
- **Five shell commands** for something every user does once.

Specs (`../claudechestra-develop/specs/`):
- `core.md`: CLI table, package layout (`deploy/`), "Run | `launchd` user agent";
- `architecture.md`, "Deployment": the plist keys (`RunAtLoad`, `KeepAlive = {SuccessfulExit: false}`, `ThrottleInterval` 60, `ProcessType` Background, `PATH` with Homebrew);
- `safety.md`;
- `decisions.md`, 2026-12-11 (setup's install home, launchd still manual).

Code:
- `deploy/com.claudechestra.core.plist` and `deploy/README.md`;
- `tests/test_deploy.py`: it pins the plist keys; those expectations move to the new tests;
- `cli.py`: `module add`'s seam injects a `CommandRunner` (`modules/install.py`: `CommandRunner` Protocol, `SubprocessRunner`, `CommandOutput`);
- `doctor.py`: the checks `run` also relies on before it starts.

Monitoring has its own plist (`claudechestra-monitoring/deploy/com.claudechestra.monitoring.plist`, `__MONITORING__/.venv/bin/claudechestra-monitoring serve`). It depends on core, so it can reuse whatever library code this task adds.

## Reasoning

**Generate the plist in code, don't ship a text template.** A pure function builds the plist as a dict, and `plistlib` writes it:
- it is valid by construction (no `plutil -lint` step);
- there are no placeholders;
- paths come from the running interpreter and the resolved config;
- the keys stay testable exactly as `test_deploy.py` tests them now.

The comments in today's XML (why `KeepAlive`, why `PATH`) move to docstrings. Rejected: shipping the XML template as package data. It is still text substitution, and still a second place to change when a key changes.

**What launchd runs:** `[sys.executable, "-m", "claudechestra", "run", "--config", <absolute config path>]`.
- `sys.executable` is the Python of the environment the CLI runs in: a checkout's `.venv`, setup's install home, or any venv. So `service install` always installs the core you just ran. Do not resolve the symlink: a venv's `python` must stay the venv's.
- `-m claudechestra` needs no lookup of the console script.
- The config is always passed, resolved to an absolute path, so the agent and the CLI read the same file. [Guess] Always passing it (rather than only when it is not the default) makes the agent independent of `HOME` quirks.

**Check before installing.** A broken setup under launchd restarts every 60 s and fills `launchd.log`. So `service install` first runs the same checks as `doctor` and refuses on any failure (`✗`), printing them. `--force` skips this. Warnings don't block.

**Idempotent, and no surprise restarts.**
- Plist missing → write it and `bootstrap`.
- Plist identical and agent loaded → nothing to do ("already installed").
- Plist identical but not loaded → `bootstrap`.
- Plist different → `bootout` (if loaded), write, `bootstrap`. That restarts the daemon. `run` already handles SIGTERM safely (core task 036): the cycle finishes, and an interrupted run is marked failed and never re-run. The command says so.
- It never restarts an unchanged agent. Restarting after an upgrade stays `launchctl kickstart -k` (documented). A `service restart` can come later if needed.

**Uninstall:** `bootout` (ignore "not loaded"), then remove the plist. It is idempotent, and nothing to do is not an error.

**Scope: core's agent only, with reusable library code.** Core must not know monitoring's command line. The plist builder and the install/uninstall logic are library functions taking an `AgentSpec` (label, program arguments, log file). Core's CLI uses them for `com.claudechestra.core`. Monitoring can add `claudechestra-monitoring service install` in a follow-up, built on the same functions.

**Safety.**
- A user agent only (`gui/<uid>` domain).
- It writes only `~/Library/LaunchAgents/<label>.plist` and creates `~/Library/Logs/claudechestra/`.
- No `sudo`, no shell: `launchctl` runs through the `CommandRunner` with an argument list.
- It never touches the vault.

## Implementation

### Library: `src/claudechestra/service.py`

- `AgentSpec` (pydantic, frozen):
  - `label: str`;
  - `program_arguments: list[str]`;
  - `log_path: Path`.
- `agent_plist(spec: AgentSpec) -> dict[str, Any]`, pure, with the keys of today's template:
  - `Label`, `ProgramArguments`, `RunAtLoad`, `KeepAlive = {"SuccessfulExit": False}`, `ThrottleInterval` 60, `ProcessType` "Background";
  - `EnvironmentVariables.PATH` = Homebrew + system path (one constant);
  - `StandardOutPath` and `StandardErrorPath` = `log_path`.
- `core_agent(python: Path, config: Path, home: Path) -> AgentSpec`, pure:
  - label `com.claudechestra.core`;
  - `[str(python), "-m", "claudechestra", "run", "--config", str(config)]`;
  - log path `<home>/Library/Logs/claudechestra/launchd.log`.
- `install_agent(spec, agents_dir, uid, runner) -> InstallOutcome` and `uninstall_agent(label, agents_dir, uid, runner) -> UninstallOutcome`:
  - the state machine above;
  - the outcome names what happened (`installed`, `updated`, `loaded`, `unchanged`, `removed`, `not_installed`) for the CLI to print;
  - `launchctl print gui/<uid>/<label>` (exit 0 = loaded) decides "loaded";
  - a failed `bootstrap` returns its output and leaves the plist in place, so the user can see what launchd refused.
- **`CommandRunner`:** reuse `modules/install.py`'s Protocol and `SubprocessRunner`. It is now used by two features, so move `CommandRunner`, `CommandOutput` and `SubprocessRunner` to a neutral module (e.g. `claudechestra/process.py`) and import them from there in `modules/install.py`. That is a pure move, its tests unchanged. Decide the module name in the plan.

### CLI: `claudechestra service install|uninstall`

- A `service_app` typer group next to `module_app`.
- `service install [--config PATH] [--force] [--print]`:
  - Resolve the config path as `run` does, and fail if the file is missing.
  - Unless `--force`, run the doctor checks; on any failure, print them and exit 1 with "fix these first, or use --force".
  - `--print` writes the plist XML to stdout and changes nothing. This is the manual path for users who want to look first.
  - Otherwise call `install_agent`, then print what happened, the plist path, the log paths, and how to pause (`Agent/STOP.md`), restart (`launchctl kickstart -k`) and uninstall.
- `service uninstall`: call `uninstall_agent` and print what happened.
- Seams: the runner, `uid`, `home` and the agents dir are injected the same way `module add` injects its runner, so tests use a fake runner and `tmp_path`, never the real `~/Library` or `launchctl`.

### `deploy/`

- Remove `deploy/com.claudechestra.core.plist`; the code is the single source.
- `deploy/README.md` becomes:
  - install with `claudechestra service install`;
  - look first with `--print`;
  - status, restart and logs, as today;
  - uninstall with `claudechestra service uninstall`;
  - the existing notes (stopping, sleep).
- README "Running" section: replace the launchd paragraph with the command.
- `tests/test_deploy.py`: replaced by `tests/test_service.py`, which keeps every key assertion.

### Tests to write first

- **`agent_plist(core_agent(...))`:**
  - the same keys and values `test_deploy.py` checks today;
  - `ProgramArguments` is exactly `[python, "-m", "claudechestra", "run", "--config", <abs config>]`;
  - every path is absolute;
  - `plistlib.dumps` → `plistlib.loads` round-trips.
- **`core_agent` with a relative config path** gets an absolute one, and the Python path is used as given (symlink not resolved).
- **`install_agent`**, with a fake runner (scripted `launchctl print` exit codes) and `tmp_path` agents dir:
  - fresh: the plist is written, and `bootstrap gui/<uid> <plist>` is called;
  - identical and loaded: no write, and no `bootout`/`bootstrap`;
  - identical, not loaded: `bootstrap` only;
  - different: `bootout`, then write, then `bootstrap`, in that order;
  - a `bootstrap` failure: the outcome carries the output, and the plist stays.
- **`uninstall_agent`:**
  - loaded: `bootout`, the plist is removed;
  - not installed: nothing called, outcome `not_installed`.
- **Every launchctl argv** is a list starting with `launchctl`, with no shell.
- **CLI** (`CliRunner`, fakes injected):
  - `--print` outputs valid plist XML and calls nothing;
  - a doctor failure → exit 1 and no plist; with `--force` → installed;
  - a missing config → exit 1;
  - `uninstall` twice → both exit 0.
- **`process.py` move:** the existing `modules/install` tests pass unchanged.
- **Integration** (`@pytest.mark.integration`, macOS only, skipped elsewhere): `install_agent` with the real `launchctl` and a throwaway label `com.claudechestra.test-<random>` whose program is `/usr/bin/true`, in a temp agents dir; then `uninstall_agent`; `launchctl print` confirms loaded, then gone. Never the real label.

### Specs (`claudechestra-develop`, same PR)

- `core.md`:
  - a CLI table row for `service install [--config PATH] [--force] [--print]` and `service uninstall`;
  - the package layout gets `service.py`, and `deploy/` becomes README only.
- `architecture.md`, "Deployment": the plist is generated by `claudechestra service install`; same keys; `ProgramArguments` runs the installing environment's Python with `--config`.
- `decisions.md`: record the choices above (generated plist, always `--config`, doctor gate with `--force`, no restart of an unchanged agent, library functions reusable by monitoring).

## Acceptance criteria

- `make check` passes, including coverage of `service.py` and the new CLI commands.
- `make test-integration` passes on a Mac, including the throwaway-label launchd test.
- Live check on the owner's Mac, from a core checkout, with a scratch config pointing at `claudechestra-vault-test`:
  - `service install --print`;
  - `service install`;
  - `launchctl print` shows the agent running with `--config <scratch>`, and `core.log` shows a cycle;
  - a second `service install` reports unchanged;
  - `service uninstall`, then nothing is loaded and no plist is left.
  - Record it in the PR. Never point it at the real vault.
- A PR into `develop`, with the spec updates.

## Out of scope

- Monitoring's `service install`: a monitoring task, after this is released.
- The entry repo: `claudechestra-setup` calls `<home>/.venv/bin/claudechestra service install --config <config>` as a step, and its docs drop the `curl` template. An entry-repo task, after this is released.
- `service status` and `service restart`. `launchctl print` and `kickstart -k` stay documented. Add them later if they're missed.
- Keeping the Mac awake (still documented: the agent does not prevent sleep).
- Releasing core 0.1.3. This ships in the next release task.

## Open questions

1. Should `service install` restart an agent whose plist is unchanged, to pick up upgraded code after `make install` or `claudechestra-setup --upgrade`? Proposed: no; restarting stays explicit (`kickstart -k`), because a restart can interrupt a run in progress.
2. Name of the module the runner moves to (`process.py` or another): settle in the plan.
