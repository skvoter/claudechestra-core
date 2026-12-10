# Running the daemon as a launchd user agent

`claudechestra service install` installs a launchd user agent, `com.claudechestra.core`, that
runs `claudechestra run`. It starts when you log in. launchd restarts it after a crash or a
failed start (a non-zero exit), at most once a minute. A clean exit (0) is not restarted. The
agent's `PATH` includes `/opt/homebrew/bin` and `/usr/local/bin`, so Homebrew tools such as
`ffmpeg` are found.

The agent runs the same Python and the same config as the command that installed it:
`<python> -m claudechestra run --config <config>`, with absolute paths. Install it from the
environment you want it to run. That can be a core checkout (`uv run claudechestra …`) or
the install folder `claudechestra-setup` made (`~/.local/share/claudechestra/.venv/bin/claudechestra …`).
Don't install it from a throwaway environment such as `uvx`: the agent breaks when that cache
is cleaned.

## Before installing

From the core checkout, in a terminal:

```sh
make install
uv run claudechestra doctor        # fix every ✗ first
uv run claudechestra run --once    # one poll cycle; answer the Keychain prompt if asked
```

## Install

```sh
uv run claudechestra service install                  # default config
uv run claudechestra service install --config PATH    # another config
```

`service install` refuses if `claudechestra doctor` reports a failure, because a broken setup
would restart once a minute. `--force` installs anyway. To see the plist first, without
changing anything:

```sh
uv run claudechestra service install --print
```

The plist goes to `~/Library/LaunchAgents/com.claudechestra.core.plist`. Running the command
again is safe:

- if nothing changed, it does nothing;
- if the plist changed (for example a new `--config`), it rewrites the plist and restarts the
  agent;
- if the agent was unloaded, it loads it again.

It never restarts an unchanged agent, so after an upgrade, restart it yourself (below).

## Status, restart, logs

```sh
launchctl print gui/$(id -u)/com.claudechestra.core      # state, pid, last exit code
launchctl kickstart -k gui/$(id -u)/com.claudechestra.core  # restart (e.g. after an update)
tail -f ~/Library/Logs/claudechestra/core.log              # daemon log (rotated, 5 × 1 MB)
cat ~/Library/Logs/claudechestra/launchd.log               # crash output, if any
```

To pause the agent without uninstalling it, create `Agent/STOP.md` in the vault (the kill
switch); delete it to resume.

## Uninstall

```sh
uv run claudechestra service uninstall
```

It stops the agent and removes its plist. Running it when nothing is installed is fine.

## Notes

- Stopping (logout, `service uninstall`, an update, `kickstart -k`) sends SIGTERM: the daemon
  finishes the current poll cycle and exits. launchd kills it 20 s later if a run is still
  going. That task is marked `failed` ("Run interrupted") when the daemon starts again, and is
  never re-run on its own.
- If `service install` fails with `Bootstrap failed: 5: Input/output error` right after an
  update, launchd was still removing the old agent. Run the command again: it loads the plist
  it already wrote.
- The Mac must be on and awake for tasks to run. Prevent sleep while plugged in (System
  Settings → Battery/Energy → "Prevent automatic sleeping when the display is off"), or keep
  it awake for a while with `caffeinate -i`. The agent does not do this for you.
