"""The ``permissions``, ``openapi-client`` and ``asyncapi-client`` commands."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer


def permissions_cmd(
    paths: Annotated[
        list[Path] | None,
        typer.Option(
            "--path",
            "-p",
            help="Source directory (or file) to scan. Repeatable. "
            "Defaults to ./src or ./app, whichever exists.",
        ),
    ] = None,
    check: Annotated[
        bool,
        typer.Option(
            "--check/--no-check",
            help="Exit non-zero when an error-level finding exists, for use "
            "as a CI step.",
        ),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="With --check, fail on warnings too.",
        ),
    ] = False,
) -> None:
    """Check every ``@requires`` guard against its contract.

    ``@requires`` validates what it can see when the module is imported —
    that each guard is callable, takes one parameter, and that the
    decorated function has a user to check. This command reads the rest of
    the contract off the source with ``ast``, without importing the
    application: a guard that raises outside the ``AppException``
    hierarchy (answered as HTTP 500 with no error code), a predicate-style
    guard whose ``return False`` is silently ignored, an ``async`` guard on
    a synchronous function, a guard that can never deny.

    Errors are contract violations that break the check at runtime;
    warnings are conventions and cases the checker could not resolve
    (a lambda guard, a guard defined outside the scanned paths, a name
    matching several definitions — reported rather than guessed). ``--check``
    fails on errors, ``--check --strict`` on warnings as well.
    """
    from tempest_fastapi_sdk.cli.openapi_errors import default_source_paths
    from tempest_fastapi_sdk.cli.permissions import analyze_permissions

    targets = list(paths or []) or default_source_paths(Path.cwd())
    if not targets:
        typer.secho(
            "No source directory found. Pass --path <dir> (expected ./src or ./app).",
            fg="red",
            err=True,
        )
        raise typer.Exit(2)

    try:
        findings = analyze_permissions(targets)
    except FileNotFoundError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if not findings:
        typer.secho(
            f"Every @requires guard honors its contract "
            f"({', '.join(str(target) for target in targets)}).",
            fg="green",
        )
        raise typer.Exit(0)

    errors = [finding for finding in findings if finding.severity == "error"]
    current: str | None = None
    for finding in findings:
        header = f"{finding.location}  {finding.function}"
        if header != current:
            typer.secho(header, fg="cyan")
            current = header
        typer.secho(
            f"  {finding.severity}: {finding.code}: {finding.message}",
            fg="red" if finding.severity == "error" else "yellow",
        )

    typer.secho(
        f"{len(findings)} finding(s), {len(errors)} error(s).",
        fg="red" if errors else "yellow",
    )

    if not check:
        raise typer.Exit(0)
    raise typer.Exit(1 if errors or strict else 0)


def openapi_client_cmd(
    spec: Annotated[
        str,
        typer.Argument(
            help="URL or path of the OpenAPI 3 specification to generate from.",
        ),
    ],
    name: Annotated[
        str | None,
        typer.Option(
            "--name",
            "-n",
            help="Integration name — becomes the package directory and the "
            "client class prefix. Defaults to the spec's info.title.",
        ),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            "-o",
            help="Output directory. Defaults to <src|app>/integrations/<name>/.",
        ),
    ] = None,
    headers: Annotated[
        list[str] | None,
        typer.Option(
            "--header",
            "-H",
            help="Header sent when fetching the spec, as 'Name: value'. "
            "Repeatable — use it for a spec behind authentication.",
        ),
    ] = None,
    target: Annotated[
        str,
        typer.Option(
            "--path",
            "-p",
            help="Project root used to resolve the default output directory. "
            "Defaults to the current working directory.",
        ),
    ] = ".",
    schemas_only: Annotated[
        bool,
        typer.Option(
            "--schemas-only",
            help="Generate only schemas.py, skipping the HTTP client.",
        ),
    ] = False,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            "-f",
            help="Overwrite generated files that already exist.",
        ),
    ] = False,
    no_format: Annotated[
        bool,
        typer.Option(
            "--no-format",
            help="Skip the `ruff format` + `ruff check --fix` pass over the "
            "generated files.",
        ),
    ] = False,
    runtime: Annotated[
        Literal["sdk", "common"],
        typer.Option(
            "--runtime",
            help="Package the generated code imports its base classes and HTTP "
            "client from: `sdk` (tempest-fastapi-sdk) or `common` "
            "(tempest-common, for a package that must not depend on the SDK).",
        ),
    ] = "sdk",
) -> None:
    """Generate Pydantic schemas + a typed HTTP client from an OpenAPI spec.

    Writes a self-contained package — ``schemas.py`` with one class per
    component and ``client.py`` with one async method per operation. Field
    names are Python-idiomatic with the wire name attached as a Pydantic
    ``alias``, and every field carries the ``title`` / ``description`` /
    ``examples`` the specification provided, so the generated module
    doubles as the integration's documentation.

    The whole directory is generated, never hand-edited: rerun with
    ``--force`` to refresh it when the third party ships a new version.
    """
    from tempest_fastapi_sdk.openapi.generate import generate_integration
    from tempest_fastapi_sdk.openapi.loader import SpecError, parse_header_options
    from tempest_fastapi_sdk.openapi.runtime import ClientRuntimeEnum

    try:
        parsed_headers = parse_header_options(list(headers or []))
        result = generate_integration(
            spec,
            target=Path(target).expanduser().resolve(),
            name=name,
            out=out.expanduser().resolve() if out is not None else None,
            headers=parsed_headers,
            schemas_only=schemas_only,
            force=force,
            run_format=not no_format,
            runtime=ClientRuntimeEnum(runtime),
        )
    except SpecError as exc:
        typer.secho(f"error: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc

    for path in result.written:
        typer.secho(f"  + {path}", fg="green")
    for path in result.skipped:
        typer.secho(f"  = {path} (exists — pass --force to overwrite)", fg="yellow")

    typer.echo(
        f"{result.schema_count} schema(s), {result.operation_count} operation(s)."
    )
    if result.unsupported:
        typer.secho(
            f"{len(result.unsupported)} construct(s) could not be modelled as "
            f"written — each line says what was generated instead, and the "
            f"ones with something to mark carry an `# openapi: unsupported` "
            f"comment in the output:",
            fg="yellow",
        )
        for note in result.unsupported:
            typer.secho(f"  - {note}", fg="yellow")

    if result.skipped and not result.written:
        raise typer.Exit(1)


def asyncapi_client_cmd(
    spec: Annotated[
        str,
        typer.Argument(
            help="URL or path of the AsyncAPI 3 document to generate from.",
        ),
    ],
    name: Annotated[
        str,
        typer.Option(
            "--name",
            "-n",
            help="Integration name — becomes the client class prefix.",
        ),
    ],
    out: Annotated[
        Path,
        typer.Option(
            "--out",
            "-o",
            help="Output directory for the generated package.",
        ),
    ],
    headers: Annotated[
        list[str] | None,
        typer.Option(
            "--header",
            "-H",
            help="Header sent when fetching the document, as 'Name: value'. "
            "Repeatable — use it for a document behind authentication.",
        ),
    ] = None,
    no_format: Annotated[
        bool,
        typer.Option(
            "--no-format",
            help="Skip the `ruff format` + `ruff check --fix` pass over the "
            "generated files.",
        ),
    ] = False,
    runtime: Annotated[
        Literal["sdk", "common"],
        typer.Option(
            "--runtime",
            help="Package the generated code imports its base classes and HTTP "
            "client from: `sdk` (tempest-fastapi-sdk) or `common` "
            "(tempest-common, for a package that must not depend on the SDK).",
        ),
    ] = "sdk",
) -> None:
    """Generate a typed WebSocket client from an AsyncAPI 3 document.

    The counterpart of ``openapi-client`` for the surface OpenAPI cannot
    describe: a connection that stays open, carries messages both ways, and
    lets the server speak first. Writes ``schemas.py`` with one class per
    payload, ``stream.py`` with the client, and a barrel re-exporting both.

    Frames are split into two tagged unions — what the client sends and what
    it receives — so a caller matching on the inbound one gets exhaustiveness
    from the type-checker.

    The document must declare ``x-tempest-perspective``. AsyncAPI's ``action``
    is relative to whoever published the document, a client is the other end
    and inverts every one of them, and a wrong inversion is invisible: the
    generated client still compiles and still type-checks, it just sends what
    it should be listening for. Documents produced by ``tempest-express-sdk``
    carry the field.
    """
    from tempest_fastapi_sdk.asyncapi.generate import generate_stream
    from tempest_fastapi_sdk.openapi.loader import SpecError, parse_header_options
    from tempest_fastapi_sdk.openapi.runtime import ClientRuntimeEnum

    try:
        result = generate_stream(
            spec,
            out=out.expanduser().resolve(),
            name=name,
            headers=parse_header_options(list(headers or [])),
            run_format=not no_format,
            runtime=ClientRuntimeEnum(runtime),
        )
    except SpecError as exc:
        typer.secho(f"error: {exc}", fg="red", err=True)
        raise typer.Exit(2) from exc

    for path in result.written:
        typer.secho(f"  + {path}", fg="green")

    typer.echo(f"{result.schema_count} schema(s), {result.message_count} frame(s).")
    if result.unsupported:
        typer.secho(
            f"{len(result.unsupported)} construct(s) could not be modelled as "
            f"written — each line says what was generated instead:",
            fg="yellow",
        )
        for note in result.unsupported:
            typer.secho(f"  - {note}", fg="yellow")
