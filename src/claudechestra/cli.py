"""Command-line interface."""

from typing import Annotated

import typer

from claudechestra import __version__
from claudechestra.doctor import DoctorDeps, exit_code, render_json, render_text, run_checks

app = typer.Typer()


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
) -> None:
    """Check git, config, Keychain secrets, the vault clone and installed modules."""
    deps = ctx.obj if isinstance(ctx.obj, DoctorDeps) else DoctorDeps.from_environment()
    results = run_checks(deps)
    typer.echo(render_json(results) if as_json else render_text(results))
    raise typer.Exit(exit_code(results))
