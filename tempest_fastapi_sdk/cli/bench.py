"""``tempest bench``: time a route and compare it with a saved result."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import parse_qsl, urlsplit

import typer
from pydantic import Field, ValidationError

from tempest_fastapi_sdk.cli.project import load_project_app
from tempest_fastapi_sdk.schemas import BaseSchema

if TYPE_CHECKING:
    from tempest_fastapi_sdk.testing.benchmark import BenchmarkResult

SCOPE_NOTE: Final[str] = (
    "In process, one request at a time: no network, no server, no concurrency."
)


class _Baseline(BaseSchema):
    """The fields ``--compare`` reads from a saved result."""

    name: str
    median_ms: float = Field(ge=0)
    queries: int = Field(ge=0)
    route: str | None = None


def _parse_header(raw: str) -> tuple[str, str]:
    """Split ``"Name: value"``.

    Args:
        raw (str): The option as typed.

    Returns:
        tuple[str, str]: Name and value.

    Raises:
        typer.BadParameter: When there is no name or no colon. The text is not
            repeated, since it may be a credential.
    """
    name, colon, value = raw.partition(":")
    if not colon or not name.strip():
        raise typer.BadParameter("a header is 'Name: value'", param_hint="--header")
    return name.strip(), value.strip()


def _parse_percentage(raw: str) -> float:
    """Read ``"20%"`` or ``"20"``.

    Args:
        raw (str): The option as typed.

    Returns:
        float: The percentage.

    Raises:
        typer.BadParameter: When it is not a number from zero up.
    """
    try:
        value = float(raw.strip().removesuffix("%"))
    except ValueError:
        value = -1.0
    if not 0 <= value < float("inf"):
        raise typer.BadParameter(
            f"{raw!r} is not a percentage such as 20%", param_hint="--max-regression"
        )
    return value


def _read_baseline(path: Path) -> _Baseline:
    """Read a saved result.

    Args:
        path (Path): The file ``--save`` wrote.

    Returns:
        _Baseline: The saved numbers.

    Raises:
        typer.BadParameter: When the file is unreadable or is not a saved result.
    """
    try:
        baseline = _Baseline.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else "not a saved result"
        raise typer.BadParameter(f"{path}: {reason}", param_hint="--compare") from exc
    return baseline


def _query_names(name: str) -> list[str]:
    """List the query string parameters of a measured request.

    Args:
        name (str): ``"GET /api/orders?status=open"``.

    Returns:
        list[str]: Their names, sorted.
    """
    query = urlsplit(name.partition(" ")[2]).query
    return sorted(key for key, _ in parse_qsl(query, keep_blank_values=True))


def _same_route(baseline: _Baseline, result: BenchmarkResult) -> bool:
    """Tell whether two results measured the same route.

    The values in the path and in the query string may differ, since an id
    belongs to one database. The names in the query string may not: a filter
    or an ``expand`` more is another request.

    Args:
        baseline (_Baseline): The saved result.
        result (BenchmarkResult): The new one.

    Returns:
        bool: Whether they compare.
    """
    if baseline.name == result.name:
        return True
    return (
        baseline.route is not None
        and baseline.route == result.route
        and _query_names(baseline.name) == _query_names(result.name)
    )


def bench_command(
    route: str = typer.Argument(
        ...,
        help=(
            "The request, as 'METHOD /path?query' or '/path' for GET, with real "
            "values in the place of {parameters}."
        ),
    ),
    header: list[str] = typer.Option(
        [], "--header", "-H", help="Header to send, 'Name: value'. Repeatable."
    ),
    body: Path | None = typer.Option(
        None,
        "--body",
        exists=True,
        dir_okay=False,
        help="File to send as the body; application/json unless a header says.",
    ),
    repetitions: int = typer.Option(
        200, "--repetitions", "-n", min=2, help="Timed requests."
    ),
    warmup: int = typer.Option(20, "--warmup", min=0, help="Requests to discard."),
    save: Path | None = typer.Option(
        None, "--save", help="Write the result to this JSON file."
    ),
    compare: Path | None = typer.Option(
        None,
        "--compare",
        help="Compare with a saved result; exit 1 when the route runs more queries.",
    ),
    max_regression: str | None = typer.Option(
        None,
        "--max-regression",
        help="With --compare, also exit 1 when the median grows more, e.g. 20%.",
    ),
    allow_writes: bool = typer.Option(
        False,
        "--allow-writes",
        help="Accept POST, PUT, PATCH and DELETE. Every request really writes.",
    ),
    rate_limit: bool = typer.Option(
        False,
        "--with-rate-limit",
        help="Keep the SDK's rate limit, which the requests skip by default.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the result as JSON."),
    app_spec: str = typer.Option(
        "", "--app", "-a", help="Import spec of the FastAPI app ('module:attr')."
    ),
) -> None:
    """Time a route of this project and count its queries.

    The app runs in this process with its lifespan, against whatever database
    the environment configures. What it prints goes to stderr, and its log
    below WARNING is silenced.

    Raises:
        typer.BadParameter: On an invalid option or baseline (exit code 2).
        typer.Exit: Exit code 1 when the route raises or answers outside 2xx, when the
            method writes and ``--allow-writes`` is missing, or when the
            comparison fails; 2 when the app cannot be imported.
    """
    from tempest_fastapi_sdk.testing.benchmark import (
        RouteBenchmarkError,
        benchmark_route,
        split_route,
    )

    try:
        split_route(route)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="ROUTE") from exc

    if max_regression is not None and compare is None:
        raise typer.BadParameter("needs --compare", param_hint="--max-regression")
    limit = _parse_percentage(max_regression) if max_regression is not None else None
    baseline = _read_baseline(compare) if compare is not None else None
    headers = dict(_parse_header(raw) for raw in header)
    if body is not None and "content-type" not in {name.lower() for name in headers}:
        headers["Content-Type"] = "application/json"

    previous = logging.root.manager.disable
    try:
        with redirect_stdout(sys.stderr):
            app = load_project_app(app_spec or None)
            logging.disable(logging.INFO)
            result = asyncio.run(
                benchmark_route(
                    app,
                    route,
                    headers=headers,
                    content=body.read_bytes() if body is not None else None,
                    repetitions=repetitions,
                    warmup=warmup,
                    allow_writes=allow_writes,
                    rate_limit=rate_limit,
                )
            )
    except RouteBenchmarkError as exc:
        refused = not allow_writes and "may write" in str(exc)
        hint = " (--allow-writes)" if refused else ""
        typer.echo(f"error: {exc}{hint}", err=True)
        raise typer.Exit(1) from exc
    finally:
        logging.disable(previous)

    if baseline is not None and not _same_route(baseline, result):
        raise typer.BadParameter(
            f"{compare} measured {baseline.name}, not {result.name}",
            param_hint="--compare",
        )
    rendered = json.dumps(asdict(result), indent=2, ensure_ascii=False)
    if as_json:
        typer.echo(rendered)
    else:
        typer.echo(f"{result.name}: {result.repetitions} requests")
        typer.echo(
            f"  median {result.median_ms} ms, IQR {result.iqr_ms} ms, "
            f"p95 {result.p95_ms} ms"
        )
        typer.echo(f"  {result.queries} queries per request, {result.query_ms} ms")
        for query in result.repeated:
            typer.echo(f"  repeated {query}")
        typer.echo(SCOPE_NOTE)
    if save is not None:
        save.write_text(rendered + "\n", encoding="utf-8")
        typer.echo(f"wrote {save}", err=True)
    if baseline is None:
        return

    if baseline.name != result.name:
        typer.echo(
            f"note: {compare} measured {baseline.name}: same route, other values",
            err=True,
        )
    change = (
        (result.median_ms / baseline.median_ms - 1) * 100 if baseline.median_ms else 0.0
    )
    typer.echo(
        f"compared with {compare}: queries {baseline.queries} -> {result.queries}, "
        f"median {baseline.median_ms} -> {result.median_ms} ms ({change:+.1f}%)",
        err=True,
    )
    failures: list[str] = []
    if result.queries > baseline.queries:
        failures.append("the route runs more queries")
    if limit is not None and change > limit:
        failures.append(f"the median grew more than {limit:g}%")
    for failure in failures:
        typer.echo(f"error: {failure}", err=True)
    if failures:
        raise typer.Exit(1)


__all__: list[str] = ["bench_command"]
