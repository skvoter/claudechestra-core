# claudechestra-core

The public core of Claudechestra: a Python library plus a daemon and CLI that runs a
plan → approve → execute loop over markdown task notes. You write a task as a note, the core
proposes a plan, you approve it, and the core runs the approved steps through installed modules
with safety limits it enforces itself. The CLI has `claudechestra run` (the daemon),
`claudechestra doctor`, `claudechestra module add`/`list`, `claudechestra service install`/`uninstall`
and `claudechestra --version`.

**Status: 0.1.3** (see [CHANGELOG.md](CHANGELOG.md)). Not on PyPI; install
from a git tag:

```sh
uv add "claudechestra-core @ git+https://github.com/skvoter/claudechestra-core@v0.1.3"
```

The design specs are not in this repository; for now they live in the owner's workspace.

## Configuration

Settings live in `~/.config/claudechestra/config.toml`. Only `vault` is required:

```toml
vault = "~/Vault"
# poll_interval_s = 45          # 30-60
# output_root = "~/AgentOutput"
# allowed_inputs = ["~/Music", "~/Movies", "~/Downloads"]
# enabled_modules = ["audio"]
# log_level = "INFO"          # DEBUG, INFO or WARNING
# namer_model = "claude-haiku-5-5"  # names new task notes

# [modules.audio]               # per-module overrides
# lufs = -14
```

A module setting can also be overridden by an environment variable named
`CLAUDECHESTRA_<MODULE>_<KEY>`, e.g. `CLAUDECHESTRA_AUDIO_LUFS=-9`.

## Secrets

Secrets never go in `config.toml`: keys that look like secrets (`*api_key*`, `*token*`,
`*secret*`, `*password*`) are rejected. Store them in the macOS Keychain under the service
`claudechestra`, using either of:

```sh
uv run keyring set claudechestra anthropic_api_key
security add-generic-password -s claudechestra -a anthropic_api_key -w
```

## Troubleshooting: `claudechestra doctor`

Run `claudechestra doctor` after installing and whenever something fails. It only reads:
it fixes nothing, does not contact the vault's remote, and never prints secret values.
It checks:

- `git` is on `PATH`;
- the config file exists and validates;
- the Anthropic API key is in the Keychain (see Secrets);
- the vault: the folder exists, is the root of a git repo, has a remote and an upstream
  branch, has `Agent/Inbox`, `Agent/Tasks` and `Agent/Logs`; a rebase in progress or
  `Agent/STOP.md` (the kill switch) is a warning;
- no `allowed_inputs` folder is, contains or sits inside the vault;
- the output root and `allowed_inputs` folders exist (warning if not);
- installed modules: enabled, not enabled, disabled by a missing system tool (e.g.
  `ffmpeg`), or invalid; and modules listed in `enabled_modules` that are not installed.
- skills: a warning for a skill that is *unavailable* because a tool only it needs is
  missing (`skill audio_mastering.download_track unavailable: missing system tool yt-dlp`;
  the rest of the module still works), and, for enabled modules, each skill that reaches
  the network with its hosts. `claudechestra module list` shows the same.

Each check prints one line, `✓` ok, `!` warning or `✗` failure, with a hint below
anything that is not ok. The exit code is 1 if any check failed, 0 otherwise.
`claudechestra doctor --json` prints the same results as a JSON list of
`{name, status, detail, hint}` objects, with `status` one of `ok`, `warn`, `fail`.

## Network in a plan

A plan step whose skill reaches the network shows a line like
`- **Network:** youtube.com, youtu.be`: the hosts its module declares (each also covers its
subdomains). They are part of what you approve: editing them changes the plan's hash, so the
plan won't run, and the runner refuses a step whose hosts differ from what the skill
declares. Steps without that line declare no network. The hosts are declared and approved,
not enforced: core can't block a tool's connections yet, and it still refuses `curl`, `wget`,
`ssh`, `scp` and remote `rsync` by name. Enabling a module is what allows its network skills.

## Running: `claudechestra run`

`claudechestra run` (or `make run`) starts the daemon in the foreground: it aborts a rebase a
crash left in the vault, then pulls, plans, runs approved tasks, commits and pushes once every
`poll_interval_s`, until SIGTERM or Ctrl-C (the current cycle finishes first).

- `claudechestra run --once` runs a single cycle and exits (`make run ARGS=--once`).
- `--config PATH` uses another config file; `claudechestra doctor --config PATH` checks it.
- It refuses to start, with exit code 1, if the config is invalid, the API key is not in the
  Keychain, or an `allowed_inputs` folder overlaps the vault.
- Logs go to `~/Library/Logs/claudechestra/core.log` (rotated, 5 × 1 MB) at `log_level`, and
  to the terminal when run in one. Secrets are never logged.
- A task left `running` by a crash is marked `failed` ("Run interrupted") on the next start;
  it is never re-run on its own.

To run it in the background at login, install it as a launchd user agent:

```sh
uv run claudechestra service install    # --config PATH for another config; --print to look first
uv run claudechestra service uninstall
```

`service install` runs `doctor` first and refuses on a failure (`--force` skips that). The
agent runs this environment's Python with your config. Restart it after an upgrade with
`launchctl kickstart -k gui/$(id -u)/com.claudechestra.core`. More (status, logs, pausing):
[deploy/README.md](deploy/README.md).

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

```sh
make install   # create .venv and install deps
make check     # lint + typecheck + test
```

| Target | Does |
|---|---|
| `make help` | List targets (default) |
| `make install` | Create `.venv` and install deps (`uv sync`) |
| `make test` | Unit tests |
| `make test-integration` | Tests marked `integration` (need system tools) |
| `make lint` | `ruff check` + `ruff format --check` |
| `make format` | `ruff format` + `ruff check --fix` |
| `make typecheck` | `mypy` (strict) |
| `make check` | `lint` + `typecheck` + `test` |
| `make run` | Run the daemon in the foreground (`ARGS=--once` for one cycle) |
| `make clean` | Remove caches and build artifacts |

## Licence

MIT, see [LICENSE](LICENSE).
