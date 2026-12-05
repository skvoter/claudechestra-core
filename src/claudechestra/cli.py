"""Command-line interface."""

from typing import Annotated

import typer

from claudechestra import __version__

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
