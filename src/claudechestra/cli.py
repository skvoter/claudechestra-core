"""Command-line interface."""

import logging
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, TypedDict

import typer
from pydantic import TypeAdapter, ValidationError

from claudechestra import __version__
from claudechestra.config import ConfigError, load_config
from claudechestra.daemon import RunDeps, build_daemon, configure_logging, install_stop_handlers
from claudechestra.doctor import (
    NOT_ENABLED,
    DoctorDeps,
    exit_code,
    render_json,
    render_text,
    run_checks,
)
from claudechestra.models import ModuleStatus
from claudechestra.modules.install import InstallSource, install_argv, parse_source
from claudechestra.modules.loader import load_modules
from claudechestra.process import CommandRunner, SubprocessRunner

app = typer.Typer()
module_app = typer.Typer(help="Install and list modules.", no_args_is_help=True)
app.add_typer(module_app, name="module")
log = logging.getLogger("claudechestra.cli")

TRUST_WARNING = (
    "Installing a module runs its code on this Mac with your permissions. "
    "Only install repos you have read."
)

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


# --- claudechestra module ... ---------------------------------------------------------------


@dataclass(frozen=True)
class ModuleDeps:
    """What `module` commands read from the machine; tests pass their own through the context."""

    run_deps: RunDeps
    runner: CommandRunner
    python: str
    """The interpreter whose environment modules are installed into (the one running core)."""
    cwd: Path

    @classmethod
    def from_environment(cls) -> "ModuleDeps":
        return cls(
            run_deps=RunDeps.from_environment(),
            runner=SubprocessRunner(),
            python=sys.executable,
            cwd=Path.cwd(),
        )


class Listing(TypedDict):
    modules: list[ModuleStatus]
    problems: list[str]


_LISTING = TypeAdapter(Listing)


def _module_deps(ctx: typer.Context, config: Path | None) -> ModuleDeps:
    deps = ctx.obj if isinstance(ctx.obj, ModuleDeps) else ModuleDeps.from_environment()
    if config is not None:
        deps = replace(deps, run_deps=replace(deps.run_deps, config_path=config))
    return deps


def _listing(deps: ModuleDeps) -> Listing:
    """Every discovered module's state under the config, in this process."""
    run_deps = deps.run_deps
    try:
        core_config = load_config(run_deps.config_path, run_deps.home)
    except ConfigError as e:
        typer.echo(f"claudechestra module: {e}", err=True)
        raise typer.Exit(1) from None
    report = load_modules(
        run_deps.entry_points, __version__, core_config, env=run_deps.env, which=run_deps.which
    )
    modules = [
        ModuleStatus(id=m.id, version=m.version, state=m.state, problems=list(m.problems))
        for m in report.modules
    ]
    return Listing(modules=modules, problems=list(report.problems))


def _line(m: ModuleStatus) -> str:
    problems = f": {'; '.join(m.problems)}" if m.problems else ""
    return f"{m.id} {m.version or '?'} {m.state}{problems}"


def _echo_listing(listing: Listing) -> None:
    for m in listing["modules"]:
        typer.echo(_line(m))
    for problem in listing["problems"]:
        typer.echo(f"! {problem}")


@module_app.command("list")
def module_list(
    ctx: typer.Context,
    as_json: Annotated[bool, typer.Option("--json", help="Print the modules as JSON.")] = False,
    config: ConfigOption = None,
) -> None:
    """Show installed modules: version, state (enabled, disabled, invalid) and problems."""
    listing = _listing(_module_deps(ctx, config))
    if as_json:
        typer.echo(_LISTING.dump_json(listing).decode())
    else:
        _echo_listing(listing)


def _source(spec: str, cwd: Path) -> InstallSource:
    try:
        return parse_source(spec, cwd)
    except ValueError as e:
        raise typer.BadParameter(str(e), param_hint="SOURCE") from None


@module_app.command("add")
def module_add(
    ctx: typer.Context,
    source: Annotated[
        str, typer.Argument(help="github:<owner>/<repo>[@<ref>], or path:<dir> for development.")
    ],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Install without asking.")] = False,
    config: ConfigOption = None,
) -> None:
    """Install a module into the core's environment with uv. It does not enable it."""
    deps = _module_deps(ctx, config)
    parsed = _source(source, deps.cwd)
    before = {(m.id, m.version) for m in _listing(deps)["modules"]}
    typer.echo(TRUST_WARNING)
    if not yes:
        typer.confirm(f"Install {parsed.label} into {deps.python}?", abort=True)

    installed = deps.runner.run(install_argv(parsed, deps.python))
    if installed.exit_code != 0:
        typer.echo(installed.output, err=True)
        hint = " (is uv installed? brew install uv)" if installed.exit_code == 127 else ""
        typer.echo(f"claudechestra module add: install failed{hint}", err=True)
        raise typer.Exit(1)

    # A package installed now is invisible to this process (editable installs work through a
    # .pth file read at startup), so the result is checked in a fresh one.
    check = [deps.python, "-m", "claudechestra", "module", "list", "--json"]
    check += ["--config", str(deps.run_deps.config_path)]
    checked = deps.runner.run(check)
    try:
        if checked.exit_code != 0:
            raise ValueError(checked.output)
        after = _LISTING.validate_json(checked.output)
    except (ValueError, ValidationError) as e:
        typer.echo(
            f"claudechestra module add: installed, but listing modules failed: {e}", err=True
        )
        raise typer.Exit(1) from None

    changed = [m for m in after["modules"] if (m.id, m.version) not in before]
    if not changed:
        typer.echo("No new or updated module found. Installed modules:")
        _echo_listing(after)
        return
    for m in changed:
        if m.state == "invalid":
            typer.echo(f"{m.id} {m.version or '?'} is invalid: {'; '.join(m.problems)}", err=True)
    if any(m.state == "invalid" for m in changed):
        raise typer.Exit(1)
    for m in changed:
        problems = f": {'; '.join(m.problems)}" if m.problems else ""
        typer.echo(f"Installed {m.id} {m.version or '?'} ({m.state}{problems})")
    _next_steps(changed, deps.run_deps.config_path)


def _next_steps(modules: list[ModuleStatus], config_path: Path) -> None:
    typer.echo("Next:")
    step = 1
    off = [m.id for m in modules if NOT_ENABLED in m.problems]
    if off:
        ids = ", ".join(f'"{i}"' for i in off)
        typer.echo(f"  {step}. add {ids} to enabled_modules in {config_path}")
        step += 1
    typer.echo(f"  {step}. run: claudechestra doctor")
    typer.echo(f"  {step + 1}. restart the daemon, so it loads the module")
