"""The ``copy``, ``migrate-dir`` and ``audit`` commands of ``tempest storage``.

The first two are :func:`~tempest_fastapi_sdk.storage.copy_storage` with the
source and the target spelled out on the command line; the third is
:meth:`StoredPathLayout.find_missing
<tempest_fastapi_sdk.storage.StoredPathLayout.find_missing>` over the paths a
database holds.
"""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from tempest_fastapi_sdk.cli._storage_store import (
    STORE_BACKENDS,
    StoreRef,
    resolve_store,
    run_storage,
)
from tempest_fastapi_sdk.cli._user_loaders import (
    _import_symbol,
    _resolve_database_url,
)
from tempest_fastapi_sdk.cli.project import load_project_settings

if TYPE_CHECKING:
    from sqlalchemy.orm import InstrumentedAttribute

    from tempest_fastapi_sdk.storage import (
        ObjectStorageClient,
        ReadableObjectStore,
        StorageCopyReport,
        StoredPathKind,
    )

_PREFIX_OPTION: Any = typer.Option(
    "", "--prefix", "-p", help="Only keys starting with this."
)
_DRY_RUN_OPTION: Any = typer.Option(
    False, "--dry-run", help="Compare both sides and write nothing."
)
_COMPARE_OPTION: Any = typer.Option(
    False,
    "--compare-content",
    help="Skip a key only when both sides hold the same bytes, not just the "
    "same size. Reads both sides.",
)
_TARGET_HELP: str = "Where to write: s3, local, s3:<bucket> or local:<bucket>."


def _fail(message: str, code: int) -> typer.Exit:
    """Report an error and build the exit that carries it.

    Args:
        message (str): What went wrong.
        code (int): The exit code.

    Returns:
        typer.Exit: The exception to raise.
    """
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


def _require_directory(store: StoreRef) -> None:
    """Refuse a local store to read from whose directory does not exist.

    Building the client would create it, and a mistyped
    ``STORAGE_LOCAL_DIR`` would read as an empty store.

    Args:
        store (StoreRef): The store about to be read.

    Raises:
        typer.Exit: Exit code 1 when the directory is not there.
    """
    if store.base_dir is not None and not store.base_dir.is_dir():
        raise _fail(f"STORAGE_LOCAL_DIR does not exist: {store.base_dir}", 1)


@asynccontextmanager
async def _open_target(
    target: StoreRef, *, dry_run: bool
) -> AsyncIterator[ObjectStorageClient]:
    """Open the store to write to, without touching the disk on a dry run.

    Building a ``LocalObjectStorageClient`` creates its directory. On a dry
    run over one that does not exist yet, an empty temporary store answers
    the same: nothing is there.

    Args:
        target (StoreRef): The store.
        dry_run (bool): Whether nothing may be written.

    Yields:
        ObjectStorageClient: The client.
    """
    if dry_run and target.base_dir is not None and not target.base_dir.exists():
        with tempfile.TemporaryDirectory() as empty:
            kwargs = {**target.kwargs, "base_dir": empty}
            async with replace(target, kwargs=kwargs).open() as client:
                yield client
        return
    async with target.open() as client:
        yield client


async def _copy(
    source: ReadableObjectStore,
    target: StoreRef,
    *,
    source_bucket: str | None,
    prefix: str,
    dry_run: bool,
    compare_content: bool,
) -> StorageCopyReport:
    """Copy one bucket or folder into ``target``.

    Args:
        source (ReadableObjectStore): Where to read from.
        target (StoreRef): Where to write.
        source_bucket (str | None): Bucket to read; ``None`` for a folder.
        prefix (str): Only keys starting with it.
        dry_run (bool): Write nothing.
        compare_content (bool): Compare bytes, not sizes.

    Returns:
        StorageCopyReport: What was, or would be, copied.
    """
    from tempest_fastapi_sdk.storage import copy_storage

    async with _open_target(target, dry_run=dry_run) as client:
        return await copy_storage(
            source,
            client,
            source_bucket=source_bucket,
            target_bucket=target.bucket,
            prefix=prefix,
            dry_run=dry_run,
            compare_content=compare_content,
        )


def storage_copy(
    source: str = typer.Argument(
        ..., help="Where to read: s3, local, s3:<bucket> or local:<bucket>."
    ),
    target: str = typer.Argument(..., help=_TARGET_HELP),
    prefix: str = _PREFIX_OPTION,
    dry_run: bool = _DRY_RUN_OPTION,
    compare_content: bool = _COMPARE_OPTION,
) -> None:
    """Copy a bucket from one store to the other, verified and resumable.

    Both sides come from the project's settings (STORAGE_* for s3,
    STORAGE_LOCAL_* for local), whatever STORAGE_BACKEND says. The source is
    only read. Every copied object is read back and compared by SHA-256. Run
    it again after an interruption: a key already at the target with the same
    size is skipped.

    Raises:
        typer.Exit: Exit code 2 when source and target are the same bucket;
            code 1 when the source bucket does not exist or a copy fails.
    """
    origin = resolve_store(source)
    destination = resolve_store(target)
    if str(origin) == str(destination):
        raise _fail(f"source and target are the same: {origin}", 2)
    _require_directory(origin)

    async def _operation() -> StorageCopyReport:
        async with origin.open() as client:
            if not await client.bucket_exists(origin.bucket):
                raise _fail(f"the source bucket does not exist: {origin}", 1)
            return await _copy(
                client,
                destination,
                source_bucket=origin.bucket,
                prefix=prefix,
                dry_run=dry_run,
                compare_content=compare_content,
            )

    report = run_storage(_operation)
    typer.echo(f"{origin} -> {destination}")
    typer.echo(report.render())


def storage_migrate_dir(
    directory: Path = typer.Argument(..., help="The folder to read."),
    target: str = typer.Argument(..., help=_TARGET_HELP),
    prefix: str = _PREFIX_OPTION,
    dry_run: bool = _DRY_RUN_OPTION,
    compare_content: bool = _COMPARE_OPTION,
) -> None:
    """Copy a plain folder into a bucket, verified and resumable.

    For files written straight to disk, without the SDK's storage client. The
    key is the path relative to the folder, and the content type comes from
    the file name. Symbolic links are not followed. For a folder that
    LocalObjectStorageClient wrote (STORAGE_LOCAL_DIR), use
    "tempest storage copy local ...".

    Raises:
        typer.Exit: Exit code 2 when the folder does not exist, or it and
            STORAGE_LOCAL_DIR contain one another; code 1 when a copy fails.
    """
    destination = resolve_store(target)
    folder = directory.resolve()
    if not folder.is_dir():
        raise _fail(f"not a directory: {directory}", 2)
    base = destination.base_dir
    if base is not None and (
        folder.is_relative_to(base) or base.is_relative_to(folder)
    ):
        raise _fail(
            f"{directory} and STORAGE_LOCAL_DIR ({base}) contain one another", 2
        )

    async def _operation() -> StorageCopyReport:
        from tempest_fastapi_sdk.storage import DirectoryObjectSource

        return await _copy(
            DirectoryObjectSource(folder),
            destination,
            source_bucket=None,
            prefix=prefix,
            dry_run=dry_run,
            compare_content=compare_content,
        )

    report = run_storage(_operation)
    typer.echo(f"{directory} -> {destination}")
    typer.echo(report.render())


def _load_kinds(spec: str) -> dict[str, StoredPathKind]:
    """Import the project's stored-path kinds.

    Only the declaration is used. The client of a ``StoredPathLayout`` often
    exists only while the service runs, so the audit builds its own.

    Args:
        spec (str): ``module:attr`` naming a ``StoredPathLayout``, a mapping
            of ``StoredPathKind``, or a zero-argument function returning one.

    Returns:
        dict[str, StoredPathKind]: The kinds, by name.

    Raises:
        typer.Exit: Exit code 2 when the spec resolves to something else.
    """
    from tempest_fastapi_sdk.storage import StoredPathKind, StoredPathLayout

    found: object = _import_symbol(spec, "--layout")
    if callable(found):
        found = found()
    if isinstance(found, StoredPathLayout):
        return found.kinds
    if isinstance(found, Mapping) and all(
        isinstance(kind, StoredPathKind) for kind in found.values()
    ):
        return dict(found)
    raise _fail(
        f"--layout {spec} is neither a StoredPathLayout nor a mapping of "
        "StoredPathKind",
        2,
    )


def _load_column(spec: str) -> InstrumentedAttribute[Any]:
    """Import one mapped column.

    Args:
        spec (str): ``module:Model.column``.

    Returns:
        InstrumentedAttribute[Any]: The column, ready for a ``select``.

    Raises:
        typer.Exit: Exit code 2 when it is not a mapped column.
    """
    from sqlalchemy.orm import ColumnProperty, InstrumentedAttribute

    model_spec, _, name = spec.rpartition(".")
    if ":" not in model_spec:
        raise _fail(f"--column must be 'module.path:Model.column', got {spec!r}", 2)
    column = getattr(_import_symbol(model_spec, "--column"), name, None)
    if not isinstance(column, InstrumentedAttribute) or not isinstance(
        column.property, ColumnProperty
    ):
        raise _fail(f"--column {spec} is not a mapped column", 2)
    return column


async def _stored_paths(columns: dict[str, InstrumentedAttribute[Any]]) -> list[str]:
    """Read the distinct paths the columns hold.

    Args:
        columns (dict[str, InstrumentedAttribute[Any]]): The columns, by the
            spec that named them.

    Returns:
        list[str]: The paths, without duplicates, ``NULL`` or ``""``.

    Raises:
        typer.Exit: Exit code 2 when a table does not exist or a column holds
            something other than text.
    """
    from sqlalchemy import select

    from tempest_fastapi_sdk.cli._database import cli_database_manager, missing_tables

    manager = cli_database_manager(_resolve_database_url())
    await manager.connect()
    try:
        tables = [column.property.columns[0].table for column in columns.values()]
        absent = await missing_tables(manager, tables)
        if absent:
            raise _fail(f"the database has no table {', '.join(absent)}", 2)
        paths: dict[str, None] = {}
        async with manager.engine.connect() as connection:
            for spec, column in columns.items():
                rows = await connection.scalars(
                    select(column).where(column.is_not(None)).distinct()
                )
                for value in rows:
                    if not isinstance(value, str):
                        raise _fail(
                            f"--column {spec} holds {type(value).__name__}, not text",
                            2,
                        )
                    if value:
                        paths[value] = None
        return list(paths)
    finally:
        await manager.disconnect()


@dataclass(frozen=True, slots=True)
class _Audit:
    """What an audit found.

    Attributes:
        checked (int): Distinct paths read from the database.
        missing (list[str]): Paths whose object is not in its bucket.
        unmatched (list[str]): Paths no declared kind can locate.
    """

    checked: int
    missing: list[str]
    unmatched: list[str]


def storage_audit(
    layout: str = typer.Option(
        ...,
        "--layout",
        "-l",
        help="module.path:attr of the StoredPathLayout, of a dict of "
        "StoredPathKind, or of a function returning one.",
    ),
    column: list[str] = typer.Option(
        ...,
        "--column",
        "-c",
        help="module.path:Model.column holding stored paths. Repeatable.",
    ),
    store: str = typer.Option(
        "",
        "--store",
        "-s",
        help="Store to look in: s3 or local. Defaults to STORAGE_BACKEND.",
    ),
) -> None:
    """List the paths in the database whose file is not in the store.

    Lists each bucket once, however many paths there are. Prints "missing"
    for a path with no object and "unmatched" for one no declared kind can
    locate. Only reads, from the database and from the store. The database is
    the one of DATABASE_URL or the project's settings.

    Raises:
        typer.Exit: Exit code 1 when a path is missing or unmatched, or the
            check cannot run; code 2 for a wrong option.
    """
    backend = store or getattr(load_project_settings(), "STORAGE_BACKEND", "s3")
    if backend not in STORE_BACKENDS:
        raise _fail("--store must be s3 or local", 2)
    target = resolve_store(backend)
    kinds = _load_kinds(layout)
    columns = {spec: _load_column(spec) for spec in column}
    _require_directory(target)

    async def _operation() -> _Audit:
        from tempest_fastapi_sdk.storage import StoredPathLayout

        paths = await _stored_paths(columns)
        async with target.open() as client:
            stored = StoredPathLayout(client, kinds)
            located: list[str] = []
            unmatched: list[str] = []
            for path in paths:
                try:
                    stored.key_of(path)
                except ValueError:
                    unmatched.append(path)
                else:
                    located.append(path)
            missing = await stored.find_missing(located)
        return _Audit(checked=len(paths), missing=missing, unmatched=unmatched)

    audit = run_storage(_operation)
    for path in audit.missing:
        typer.echo(f"missing {path}")
    for path in audit.unmatched:
        typer.echo(f"unmatched {path}")
    typer.echo(
        f"{backend}: {audit.checked} path(s) checked, {len(audit.missing)} "
        f"missing, {len(audit.unmatched)} unmatched",
        err=True,
    )
    if audit.missing or audit.unmatched:
        raise typer.Exit(1)


__all__: list[str] = ["storage_audit", "storage_copy", "storage_migrate_dir"]
