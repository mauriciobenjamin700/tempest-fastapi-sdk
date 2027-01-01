"""``tempest bundle``: the code one symbol reaches, to paste into an AI chat."""

from __future__ import annotations

import difflib
from pathlib import Path

import typer

from tempest_fastapi_sdk.cli._clipboard import deliver, estimate_tokens
from tempest_fastapi_sdk.cli.project import ensure_project_on_path
from tempest_fastapi_sdk.cli.route_bundle import (
    collect_symbol_files,
    project_index,
    render_files,
)


def _starts(symbol: str, root: Path) -> list[tuple[str, str]]:
    """Find what to start from.

    Args:
        symbol (str): ``module:Name`` or ``module``.
        root (Path): The project root, resolved.

    Returns:
        list[tuple[str, str]]: Module and name; every definition of the
        module when no name was given.

    Raises:
        typer.Exit: Exit code 1 when the module or the name is not there;
            close names are suggested.
    """
    module_name, _, name = symbol.partition(":")
    module = project_index(root, module_name).load(module_name)
    if module is None:
        typer.echo(f"error: no module {module_name} in this project.", err=True)
        raise typer.Exit(1)
    if not name:
        return [(module_name, found) for found in module.definitions]
    top = name.split(".", 1)[0]
    known = [*module.definitions, *module.imports]
    if top not in known:
        typer.echo(f"error: {module_name} has no {top}.", err=True)
        for suggestion in difflib.get_close_matches(top, known, n=3, cutoff=0.5):
            typer.echo(f"  did you mean: {module_name}:{suggestion}", err=True)
        raise typer.Exit(1)
    return [(module_name, top)]


def bundle_command(
    symbol: str = typer.Argument(
        ...,
        help=(
            "What to start from, as 'module:Name' "
            "(e.g. 'src.services:OrderService'): a class, a task, a consumer, "
            "any top-level function. 'module' alone takes all it defines."
        ),
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the markdown to this file."
    ),
    copy: bool = typer.Option(
        False, "--copy", help="Put the markdown in the clipboard instead of stdout."
    ),
    max_depth: int | None = typer.Option(
        None,
        "--max-depth",
        min=0,
        help=(
            "Reference hops to follow (0 = only the files defining it). "
            "Unlimited when omitted."
        ),
    ),
) -> None:
    """Bundle the code a symbol reaches into markdown for an AI chat.

    The source is read, never imported or run. Only the project's own ``.py``
    files go in; the bundle is still your source code, so review it before
    pasting it into a third-party service.

    Raises:
        typer.Exit: Exit code 1 when the symbol does not exist, or when
            ``--copy`` finds no clipboard program.
    """
    root = ensure_project_on_path(None).resolve()
    starts = _starts(symbol, root)
    files = collect_symbol_files(
        starts, root, first_module=starts[0][0] if starts else None, max_depth=max_depth
    )
    if not files:
        typer.echo(f"error: {symbol} reaches no code of this project.", err=True)
        raise typer.Exit(1)
    markdown = "\n".join([f"# Bundle: `{symbol}`", "", *render_files(files)]) + "\n"
    deliver(markdown, output, copy=copy)
    total = sum(item.line_count for item in files)
    typer.echo(
        f"{symbol}: {len(files)} file(s), {total} line(s). "
        f"{estimate_tokens(markdown)} "
        "The bundle is your source code: review it before pasting it anywhere.",
        err=True,
    )


__all__: list[str] = ["bundle_command"]
