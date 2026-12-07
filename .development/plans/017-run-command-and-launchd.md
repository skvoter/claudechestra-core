# Plan 017: `claudechestra run`, composition root and launchd agent

## Summary

Wire every Phase 1 component into a running daemon. `daemon.py` is the single composition
root: `build_daemon(config, deps)` creates the concrete adapters (sync, store, KB, run logs,
runner, committer, planner, orchestrator, poller) and returns a `Daemon` with `startup()`,
`run_cycle()` and `run_forever(stop)`. `claudechestra run [--once] [--config PATH]` loads the
config, sets up logging to `~/Library/Logs/claudechestra/core.log`, builds the daemon, aborts a
stale rebase and loops one poll cycle every `poll_interval_s` until SIGTERM/SIGINT. A launchd
plist template and `deploy/README.md` cover installing it as a user agent. Two clean-ups the
owner assigned ride along: one shared vault-overlap helper for the runner and doctor, and a
`--config` option.

Worktree `/private/tmp/claude-501/s/651349712021/scratchpad/core-017`, branch
`017-run-command-and-launchd`, from `origin/develop` (004-016 and 019 merged).

## Review outcome (approved with one change)

1. **Changed:** the plist uses `KeepAlive = {SuccessfulExit: false}`: launchd restarts the
   daemon only after a non-zero exit (crash, startup error), not after a clean exit 0.
2. `--config PATH` on both `run` and `doctor`, no env-var form.
3. No `ExitTimeOut` key; launchd's default (20 s) stays.
4. Emit `MODULE_DISABLED` at startup, as planned.
5. All [Guess]es accepted.

## What the code already gives (read before planning)

- `MarkdownTaskStore(vault, clock, *, is_committed=...)` (required argument, 019).
- `LocalRunner(*, skills, read_roots, vault, kb, run_log_factory, timeout_s, niceness)`; it
  is a `TouchedPaths` (`touched_paths()` / `reset_touched()`) for KB notes skills wrote, and
  refuses read roots overlapping the vault (`_refuse_vault_overlap`).
- `MarkdownRunLog(vault, ctx, *, now, home)` with `.path` = `Agent/Logs/<run_id>.md`.
- `AgentCommitter(sync, *, agent, kb, notifier, clock)` with `checkpoint()`;
  `Poller(*, sync, store, handler, committer, sync_notes, notifier, vault, clock)`;
  `RecordedPaths`; `STOP_FILE`.
- `Orchestrator(*, store, planner, runner, notifier, skills_provider, clock, new_run_id,
  checkpoint, output_root)`. A task found `running` with no status written by this process
  is failed with `INTERRUPTED_MESSAGE`, so **crash recovery of `running` tasks needs no new
  code**: a fresh process has an empty `_last_written`, and the first cycle handles them.
- `make_claude_planner(secrets, model, output_root)` raises `PlanningError` if the Keychain
  key is missing.
- `discover()`, `load_modules(entry_points, core_version, config, *, env, which)`,
  `SkillRegistry(report)`.
- `VaultSync.abort_stale_rebase()`; `LogNotifier`; `new_run_id(now, rand)`, `random_suffix`.
- `doctor.check_read_roots` has its own copy of the overlap logic; `DoctorDeps` is injected
  through `ctx.obj`.

## Steps

1. **Shared vault-overlap helper (follow-up 8).**
   `runner/jail.py`: `vault_overlaps(read_roots: Sequence[Path], vault: Path) -> list[Path]`
   returns the roots (as given) whose resolved path equals the resolved vault, is inside it,
   or contains it. `LocalRunner.__init__` raises `ValueError` if the list is non-empty (same
   message as today); `doctor.check_read_roots` reports the same list. Delete
   `_refuse_vault_overlap` and the inline comprehension. It lives in `jail.py` because it is a
   read-root safety rule and both callers already depend on the runner package.

2. **Fake module writes a KB note.** `tests/fake_module/skills.py`: `Echo.run` also writes
   `fake/echo.md` through `ctx.kb`, so the daemon test can prove KB writes get committed.
   (`Echo.run` is not called by any other test; adding a second skill would break three
   loader assertions that list the module's skills.) Description updated to match.

3. **`daemon.py`: composition root.**
   ```python
   LOG_FILE = Path("Library/Logs/claudechestra/core.log")  # relative to home  [Guess]

   @dataclass(frozen=True)
   class RunDeps:
       """What `run` reads from the machine; tests pass their own through `ctx.obj`."""
       config_path: Path
       home: Path
       secrets: SecretStore
       entry_points: Sequence[EntryPoint]
       env: Mapping[str, str]
       which: Which = shutil.which
       clock: Callable[[], datetime] = _now          # datetime.now().astimezone()
       planner: Planner | None = None                # None -> make_claude_planner
       log_file: Path | None = None                  # None -> home / LOG_FILE

       @classmethod
       def from_environment(cls, config_path: Path | None = None) -> "RunDeps": ...

   class Daemon:
       def __init__(self, *, sync: VaultSync, poller: Poller, poll_interval_s: float) -> None
       def startup(self) -> None        # abort_stale_rebase(), log if one was aborted
       def run_cycle(self) -> CycleReport
       def run_forever(self, stop: threading.Event) -> None

   def build_daemon(config: CoreConfig, deps: RunDeps) -> Daemon
   ```
   `build_daemon`, in this order:
   1. `report = load_modules(deps.entry_points, __version__, config, env=deps.env,
      which=deps.which)`; `registry = SkillRegistry(report)`; log each module's state and,
      for each module in `enabled_modules` that is disabled, invalid or not installed, a
      warning plus a `MODULE_DISABLED` event to the notifier. **[Guess]**
   2. `planner = deps.planner or make_claude_planner(deps.secrets, config.planner_model,
      config.output_root)` (follow-up 5). Early, so a missing key fails before anything else
      is built.
   3. `sync = VaultSync(config.vault)`; `store = MarkdownTaskStore(config.vault, clock,
      is_committed=sync.is_committed)` (follow-up 1); `kb = MarkdownKnowledgeBase(vault)`.
   4. `run_logs = RecordedPaths()`; `sync_notes = RecordedPaths()`; run log factory
      `_recording(partial(MarkdownRunLog, config.vault), run_logs)`: calls the partial, adds
      `log.path` to `run_logs`, returns the log (follow-up 2).
   5. `runner = LocalRunner(skills=registry, read_roots=config.allowed_inputs,
      vault=config.vault, kb=kb, run_log_factory=..., timeout_s=config.run_timeout_s)`.
   6. `committer = AgentCommitter(sync, agent=[store, run_logs, sync_notes], kb=[runner],
      notifier=notifier, clock=clock)` (follow-ups 3 and 4: built before the orchestrator).
   7. `orchestrator = Orchestrator(store=store, planner=planner, runner=runner,
      notifier=notifier, skills_provider=registry.enabled_skills, clock=clock,
      new_run_id=lambda: new_run_id(clock(), random_suffix),
      checkpoint=committer.checkpoint, output_root=config.output_root)`.
   8. `poller = Poller(sync=sync, store=store, handler=orchestrator, committer=committer,
      sync_notes=sync_notes, notifier=notifier, vault=config.vault, clock=clock)`.
   Notifier is `LogNotifier()`. Construction errors (missing key → `PlanningError`, overlap →
   `ValueError`) propagate to the CLI.

   `run_forever(stop)`: `startup()` (follow-up 9), then `while not stop.is_set():
   run_cycle()` (any exception is logged with `log.exception` and the loop goes on), then
   `stop.wait(poll_interval_s)`. A stop during a cycle lets the cycle finish; a stop during
   the wait returns at once. `run_cycle` logs a one-line summary of the `CycleReport`.

   Recording the run log path at creation is safe: `LocalRunner._run` calls the factory and
   `begin()` back to back, and the orchestrator's checkpoint runs before `runner.run`, so no
   commit can see the path before the file exists.

4. **Logging.** `daemon.configure_logging(log_file: Path, *, stderr: bool) -> list[Handler]`:
   configures the `claudechestra` logger (not the root logger, so `anthropic`/`httpx` request
   logs stay out) at INFO with a `RotatingFileHandler` (1 MB × 5 **[Guess]**), creating the
   folder, plus a stderr handler when `stderr` is true (`sys.stderr.isatty()` in the CLI).
   Returns the handlers so tests can remove them. No code path logs the API key; a test
   asserts it never appears in `core.log`.

5. **Stop handling.** `daemon.install_stop_handlers(stop: threading.Event) -> Callable[[],
   None]`: SIGTERM and SIGINT set `stop`; returns a function restoring the old handlers.

6. **CLI `run` (+ `--config` for `run` and `doctor`, follow-up 10).**
   ```
   claudechestra run [--once] [--config PATH]
   claudechestra doctor [--json] [--config PATH]
   ```
   `run`: deps = `ctx.obj` if it is a `RunDeps`, else `RunDeps.from_environment()`; a given
   `--config` replaces `deps.config_path`. Then `load_config` (a `ConfigError` → message on
   stderr, exit 1), `configure_logging`, `build_daemon` (a construction error → logged and on
   stderr, exit 1), then with `--once`: `startup()` + one `run_cycle()`, exit 0; otherwise
   install stop handlers and `run_forever`, exit 0 on stop. `doctor --config PATH` does the
   same replacement on `DoctorDeps` (`from_environment(config_path=None)` gains the optional
   argument). Decision: **both get `--config`**. It costs a few lines, lets the e2e repo and
   a second test vault run without touching `~/.config`, and keeps `doctor` checking exactly
   the config `run` uses. No env-var form.

7. **launchd.** `deploy/com.claudechestra.core.plist`, a template with two placeholders,
   `__HOME__` and `__CORE__` (the core checkout):
   - `Label` `com.claudechestra.core`; `ProgramArguments`
     `[__CORE__/.venv/bin/claudechestra, run]`; `RunAtLoad` true; `KeepAlive` `{SuccessfulExit: false}` (review change);
     `ProcessType` `Background`; `ThrottleInterval` 60 **[Guess]** (a config error otherwise
     restarts every 10 s);
   - `EnvironmentVariables.PATH` =
     `/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin` (follow-up 7; the
     command helper passes `PATH` on to tools, so ffmpeg is found);
   - `StandardOutPath`/`StandardErrorPath` `__HOME__/Library/Logs/claudechestra/launchd.log`
     (only crash tracebacks land there; normal logs go to `core.log`).
   `deploy/README.md`: render with `sed`, `mkdir -p ~/Library/Logs/claudechestra`,
   `plutil -lint`, copy to `~/Library/LaunchAgents/`, `launchctl bootstrap gui/$(id -u) ...`,
   status with `launchctl print gui/$(id -u)/com.claudechestra.core`, restart with
   `launchctl kickstart -k ...`, `bootout` to uninstall, where the logs are. Run
   `claudechestra doctor` and `claudechestra run --once` from a terminal first (also so the
   Keychain access prompt is answered once). Mac must be awake: docs only, pointing at
   Energy settings / `caffeinate`; nothing in the plist (task's open question, recommended
   answer).

8. **Makefile, README.** `make run` → `uv run claudechestra run $(ARGS)` (in `.PHONY`, with a
   `## ` help text). README: drop "daemon not wired up yet", add a short "Running" section
   (`make run`, `run --once`, `--config`, log file, link to `deploy/README.md`) and the new
   target in the table.

9. **Specs** (Edit tool, small): `core.md` CLI table (`run [--once] [--config PATH]`,
   `doctor --config`), `core.md` layout comment for `daemon.py`; `architecture.md` Deployment
   (log file, plist PATH, `ThrottleInterval`, crash → `running` task failed on next start);
   `safety.md` one clause that doctor and runner share `vault_overlaps`.

10. `make format`, `make check`, coverage on changed modules; plan notes; push; PR.

## Files touched

New: `src/claudechestra/daemon.py`, `deploy/com.claudechestra.core.plist`,
`deploy/README.md`, `tests/test_daemon.py`, `tests/test_deploy.py`.
Changed: `src/claudechestra/cli.py` (`run`, `--config`), `src/claudechestra/doctor.py`
(`vault_overlaps`, `from_environment(config_path)`), `src/claudechestra/runner/jail.py`
(`vault_overlaps`), `src/claudechestra/runner/local.py` (uses it),
`tests/fake_module/skills.py` (Echo writes a KB note), `tests/runner/test_jail.py`,
`tests/test_cli.py`, `tests/test_doctor.py` (if needed), `Makefile`, `README.md`.
No new dependencies.

## Tests first

All offline; nothing touches `~/Library/LaunchAgents`, calls `launchctl`, or reads the real
Keychain (`FakeSecretStore`, injected `which`, entry point
`EntryPoint("fake", "tests.fake_module:module", ...)`, `home`/`log_file` under `tmp_path`).
Git tests use the existing `vaults` fixture (bare remote + "mac" + "phone") and skip without
git, as elsewhere.

- `tests/runner/test_jail.py`: `vault_overlaps` for equal, inside, contains, a sibling with
  a shared name prefix (`vault2` vs `vault`: no overlap), a symlink to the vault (overlap),
  and none. Existing runner and doctor overlap tests keep passing unchanged.
- `tests/test_daemon.py`:
  - `build_daemon` + fake planner (`FakePlanner` returning one `fake.echo` step) on the
    `vaults` world: cycle 1 turns an inbox/`new` note into `planned` and pushes; the phone
    approves; cycle 2 runs it through the real `LocalRunner` → `done`; on the remote,
    `Agent/Logs/<run_id>.md` and `KB/fake/echo.md` are committed by `agent`, and the output
    file exists. (Covers follow-ups 1-4 and 6.)
  - `build_daemon` with `planner=None` and an empty `FakeSecretStore` raises `PlanningError`
    (follow-up 5); with the key present it builds (no network: the client is not called).
  - `build_daemon` with an `allowed_inputs` entry inside the vault raises `ValueError`.
  - A module listed in `enabled_modules` but missing its system tool → `MODULE_DISABLED`
    logged (via `caplog`) and the daemon still builds.
  - `startup()` aborts a rebase left in progress in the mac clone (made with a real
    conflicting rebase), and is a no-op otherwise.
  - A note left `running` (crash) is `failed` with the interrupted message after the first
    cycle.
  - `run_forever`: with a fake poller-like cycle counter, stop set during the wait returns
    within ~1 s although `poll_interval_s` is 30; stop set during a cycle lets that cycle
    finish and starts no other; an exception in a cycle is logged and the loop continues.
    (`Daemon` takes the poller by constructor, so a tiny fake with `run_cycle()` works; the
    type is a small `Cycle` Protocol if mypy needs one.)
  - `configure_logging` writes to the given file, creates the folder, adds a stderr handler
    only when asked; handlers removed in a fixture.
  - `install_stop_handlers`: `os.kill(os.getpid(), SIGTERM)` sets the event; the restore
    function puts the old handler back.
- `tests/test_cli.py`:
  - `run --once` with `obj=RunDeps(...)` (fake planner, fake secrets, tmp log file) exits 0,
    the task note is `planned`, and `core.log` exists and does not contain the key.
  - `run --once --config <tmp>/other.toml` uses that file; a missing config exits 1 with the
    path in the output.
  - `run --once` with no key in the fake store (and `planner=None`) exits 1 with the
    Keychain hint, not a traceback.
  - `doctor --config <missing path>` reports `✗ config` naming that path.
- `tests/test_deploy.py`: the plist parses with `plistlib.loads`; `Label`, `RunAtLoad`,
  `KeepAlive == {"SuccessfulExit": False}`, `ProcessType == "Background"`, `ProgramArguments[-1] == "run"`; `PATH`
  contains `/opt/homebrew/bin`, `/usr/local/bin`, `/usr/bin`, `/bin`, `/usr/sbin`, `/sbin`
  with Homebrew before `/usr/bin`; after replacing the placeholders every path value is
  absolute and no `__` placeholder is left.

## Risks and [Guess]es

- **[Guess]** Log file `~/Library/Logs/claudechestra/core.log`, rotating 1 MB × 5; only the
  `claudechestra` logger is configured.
- **[Guess]** `ThrottleInterval` 60 s with `KeepAlive = {SuccessfulExit: false}`: a startup
  error (bad config, missing key, exit 1) restarts at most once a minute and logs the error each
  time, rather than giving up; a clean exit 0 is not restarted.
- **[Guess]** Startup warns and emits `MODULE_DISABLED` for enabled modules that cannot load;
  the daemon still runs with the rest.
- **[Guess]** `RunDeps.planner` override exists for tests and the e2e repo; `None` in
  production.
- **[Guess]** Plist template with `__HOME__`/`__CORE__` placeholders rendered by `sed` in the
  README; no `service install` command (out of scope per the task).
- Shutdown during a run: launchd sends SIGTERM and, after `ExitTimeOut` (default 20 s),
  SIGKILL to the process group, so a long run is cut short on logout/bootout. The next start
  fails that task as interrupted (existing orchestrator behaviour). Ctrl-C in a terminal also
  reaches the runner's child (same process group) and fails the run. Accepted; documented.
- `RunDeps` and `DoctorDeps` overlap (config path, home, secrets, entry points, env, which).
  Two copies only; not merged now (rule of three). Could merge if the reviewer prefers.
- Extending the fake module's `Echo` to write a KB note changes a shared test fixture; only
  its `run` changes, which no other test calls.
- The daemon integration test spawns the runner child (like `tests/runner/test_local.py`),
  so it takes about a second.

## Open questions for the owner

All answered in review (see "Review outcome" above).

## Implementation notes

- `Daemon` takes the poller as a small `Cycle` Protocol (`run_cycle() -> CycleReport`), so the
  loop tests use a counting fake; `startup()` uses a `VaultSync` with a fake `GitRun` there.
- `run` exits 1 on a construction error and logs `cannot start: ...` to `core.log`; a failure
  in `startup()` (e.g. the vault is not a git repo) propagates and exits non-zero, which launchd
  restarts at most once a minute.
- Extra tests beyond the plan: `run` without `--once` stops cleanly on SIGTERM (exit 0, old
  handler restored), and `RunDeps.from_environment(config_path)`.
- Spec edits (specs/ is not a git repo): `core.md` layout (`daemon.py`, `deploy/`) and CLI
  table (`run [--once] [--config PATH]`, `doctor --config`); `architecture.md` Deployment
  (plist keys, PATH, crash recovery); `safety.md` Limits (shared `vault_overlaps`).
