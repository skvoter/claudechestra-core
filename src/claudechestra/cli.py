"""Command-line interface."""

import logging
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Annotated

import typer

from claudechestra import __version__
from claudechestra.config import ConfigError, load_config
from claudechestra.daemon import RunDeps, build_daemon, configure_logging, install_stop_handlers
from claudechestra.doctor import DoctorDeps, exit_code, render_json, render_text, run_checks

app = typer.Typer()
log = logging.getLogger("claudechestra.cli")

ConfigOption = Annotated[
    Path | None,
    typer.Option(
        "--config",
        help="Config file to use instead of ~/.config/claudechestra/config.toml.",
        dir_okay=False,
    ),
]


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"claudechestra {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Claudechestra: plan, approve and execute tasks from markdown notes."""
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


@app.command()
def doctor(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the results as JSON.")] = False,
    config: ConfigOption = None,
) -> None:
    """Check git, config, Keychain secrets, the vault clone and installed modules."""
    deps = ctx.obj if isinstance(ctx.obj, DoctorDeps) else DoctorDeps.from_environment()
    if config is not None:
        deps = replace(deps, config_path=config)
    results = run_checks(deps)
    typer.echo(render_json(results) if as_json else render_text(results))
    raise typer.Exit(exit_code(results))


@app.command()
def run(
    ctx: typer.Context,
    once: Annotated[bool, typer.Option("--once", help="Run a single poll cycle and exit.")] = False,
    config: ConfigOption = None,
) -> None:
    """Start the daemon: one poll cycle every poll_interval_s until SIGTERM or Ctrl-C."""
    deps = ctx.obj if isinstance(ctx.obj, RunDeps) else RunDeps.from_environment()
    if config is not None:
        deps = replace(deps, config_path=config)
    try:
        core_config = load_config(deps.config_path, deps.home)
    except ConfigError as e:
        typer.echo(f"claudechestra run: {e}", err=True)
        raise typer.Exit(1) from None
    configure_logging(
        deps.resolved_log_file(), stderr=sys.stderr.isatty(), level=core_config.log_level
    )
    try:
        daemon = build_daemon(core_config, deps)
    except Exception as e:
        log.error("cannot start: %s: %s", type(e).__name__, e)
        typer.echo(f"claudechestra run: cannot start: {e}", err=True)
        raise typer.Exit(1) from None
    if once:
        daemon.startup()
        daemon.run_cycle()
        return
    stop = threading.Event()
    restore = install_stop_handlers(stop)
    try:
        daemon.run_forever(stop)
    finally:
        restore()
