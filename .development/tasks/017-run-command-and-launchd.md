# 017 — `claudechestra run`, composition root and launchd agent

## Context

Phase 1: "`claudechestra run` and launchd plist" (`../specs/core.md` CLI, `../specs/architecture.md` Deployment). Wires every Phase 1 component into the running daemon. Depends on 004-015.

## Reasoning

- One composition root (`daemon.py: build_daemon(config, overrides)`) creates the concrete adapters; everything else receives dependencies via constructors. Tests and `doctor` reuse it with overrides.
- `launchd` user agent: start at login, restart on crash (`KeepAlive`). Daemon logs go to a file outside the vault.

## Implementation

### Files

```
src/claudechestra/daemon.py
src/claudechestra/cli.py               # add `run`
deploy/com.claudechestra.core.plist    # template
deploy/README.md                       # install/uninstall with launchctl
Makefile                               # add `run` target
tests/test_daemon.py
```

### Daemon

- `build_daemon(config, *, secrets, entry_points, clock, ...) -> Daemon`: loads modules (013), creates store, KB, sync, planner, runner, orchestrator, poller.
- `Daemon.run_forever(stop_event)`: on startup abort any stale rebase and fail `running` tasks left from a crash (via orchestrator); then loop `run_cycle()` every `poll_interval_s`. SIGTERM/SIGINT set `stop_event`; the current cycle finishes (or the run is killed by its own timeout), then exit 0.
- Logging: stdlib `logging` to `~/Library/Logs/claudechestra/core.log` [Guess] with rotation, plus stderr when run in a terminal. Never log secrets.
- `claudechestra run [--once]`: `--once` runs a single cycle (handy for testing and for the e2e test).

### launchd

- Plist template with `Label`, `ProgramArguments` (absolute path to the venv's `claudechestra run`), `RunAtLoad`, `KeepAlive`, `ProcessType=Background`, `StandardOutPath`/`StandardErrorPath`.
- `deploy/README.md`: `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/...`, `bootout`, how to check status.
- `[Guess]` A `claudechestra service install/uninstall` command can come later; out of scope here.

### Tests to write first

- `build_daemon` with fakes/overrides returns a daemon whose single cycle processes a task in a temp vault.
- `run --once` via `CliRunner` with an override hook exits 0.
- Stop event set during the sleep → loop exits promptly.
- Plist is valid XML/plist (`plistlib.loads`) and contains `KeepAlive` and `RunAtLoad`.

## Acceptance criteria

- `make run` starts the daemon in the foreground with the user's config.
- `make check` passes; PR into `develop`.

## Out of scope

- Phase 1b status file/events. Auto-installing the agent.

## Open questions

- Mac must be awake (decisions.md guess). Should the plist or docs suggest `caffeinate`/power settings? Recommend docs only.
