# Running the daemon as a launchd user agent

`com.claudechestra.core.plist` runs `claudechestra run` as a launchd user agent: it starts
when you log in and launchd restarts it after a crash or a failed start (a non-zero exit;
`KeepAlive` with `SuccessfulExit = false`), at most once a minute (`ThrottleInterval`). A
clean exit (0) is not restarted. The agent's `PATH` includes `/opt/homebrew/bin` and
`/usr/local/bin`, so Homebrew tools such as `ffmpeg` are found.

## Before installing

From the core checkout, in a terminal:

```sh
make install
uv run claudechestra doctor        # fix every ✗ first
uv run claudechestra run --once    # one poll cycle; answer the Keychain prompt if asked
```

## Install

The plist is a template: replace `__HOME__` with your home folder and `__CORE__` with the
path of this checkout. From the core checkout:

```sh
mkdir -p ~/Library/Logs/claudechestra ~/Library/LaunchAgents
sed -e "s|__HOME__|$HOME|g" -e "s|__CORE__|$PWD|g" deploy/com.claudechestra.core.plist \
  > ~/Library/LaunchAgents/com.claudechestra.core.plist
plutil -lint ~/Library/LaunchAgents/com.claudechestra.core.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.claudechestra.core.plist
```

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
launchctl bootout gui/$(id -u)/com.claudechestra.core
rm ~/Library/LaunchAgents/com.claudechestra.core.plist
```

## Notes

- Stopping (logout, `bootout`, `kickstart -k`) sends SIGTERM: the daemon finishes the current
  poll cycle and exits. launchd kills it 20 s later if a run is still going; that task is
  marked `failed` ("Run interrupted") when the daemon starts again, and is never re-run on its
  own.
- The Mac must be on and awake for tasks to run. Prevent sleep while plugged in (System
  Settings → Battery/Energy → "Prevent automatic sleeping when the display is off"), or keep
  it awake for a while with `caffeinate -i`. The agent does not do this for you.
