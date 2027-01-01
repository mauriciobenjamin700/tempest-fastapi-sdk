"""``tempest db backup`` / ``backups`` / ``restore``.

Split out of ``cli/db.py``, which registers these commands.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db import BackupShipper, DatabaseBackup
    from tempest_fastapi_sdk.settings import BackupSettings

_DATABASE_URL_OPTION: Any = typer.Option(
    None,
    "--database-url",
    help="Override DATABASE_URL for this run.",
)


def _database_url(explicit: str | None) -> str:
    """Resolve the database URL, or stop with the guidance.

    Args:
        explicit (str | None): The ``--database-url`` value.

    Returns:
        str: The URL.
    """
    from tempest_fastapi_sdk.cli.db import _fail_no_database_url, _resolve_database_url

    url = _resolve_database_url(explicit)
    if url is None:
        _fail_no_database_url()
    return url


def _backup_settings() -> BackupSettings | None:
    """Find the project's ``BackupSettings``.

    When there is none, whatever stopped the settings from loading goes to
    stderr: a ``BACKUP_DIR`` or ``BACKUP_BUCKET`` ignored in silence would send
    the dump to another folder.

    Returns:
        BackupSettings | None: The settings, or ``None`` when the project has
        none or composes no ``BackupSettings``.
    """
    from tempest_fastapi_sdk.settings import BackupSettings as _BackupSettings
    from tempest_fastapi_sdk.utils._settings_discovery import discover_settings

    discovery = discover_settings(None)
    for candidate in discovery.candidates:
        if isinstance(candidate, _BackupSettings):
            return candidate
    for note in discovery.notes:
        typer.echo(note, err=True)
    return None


def _database_backup(url: str, settings: BackupSettings | None) -> DatabaseBackup:
    """Build the helper over the project's backup directory.

    Args:
        url (str): The database URL.
        settings (BackupSettings | None): The project's settings.

    Returns:
        DatabaseBackup: Writing to ``BACKUP_DIR``, or to ``backups/``.
    """
    from tempest_fastapi_sdk.db import DatabaseBackup as _DatabaseBackup

    return _DatabaseBackup(
        url, directory=None if settings is None else Path(settings.BACKUP_DIR)
    )


def _shipper(backup: DatabaseBackup, settings: BackupSettings | None) -> BackupShipper:
    """Point a backup at ``BACKUP_BUCKET``.

    Args:
        backup (DatabaseBackup): The database.
        settings (BackupSettings | None): The project's settings.

    Returns:
        BackupShipper: The shipper.

    Raises:
        typer.Exit: With code 2 when there is no bucket configured, or no
            store to reach it.
    """
    from tempest_fastapi_sdk.db import BackupShipper as _BackupShipper

    if settings is None or not settings.BACKUP_BUCKET:
        typer.echo(
            "error: no backup bucket. Compose BackupSettings and StorageSettings "
            "into your Settings class and set BACKUP_BUCKET.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        return _BackupShipper(
            settings.build_backup_storage(),
            backup,
            bucket=settings.BACKUP_BUCKET,
            prefix=settings.BACKUP_PREFIX,
        )
    except (ImportError, RuntimeError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc


def _reach[ResultT](work: Callable[[], Awaitable[ResultT]]) -> ResultT:
    """Run a call to the store, turning its failure into an exit code.

    Args:
        work (Callable[[], Awaitable[ResultT]]): The call.

    Returns:
        ResultT: Its result.

    Raises:
        typer.Exit: With code 1 when the store refuses or does not answer.
    """
    from tempest_common.errors import TempestError

    from tempest_fastapi_sdk.cli._storage_store import error_reason
    from tempest_fastapi_sdk.db import BackupUploadError
    from tempest_fastapi_sdk.exceptions import AppException

    async def _call() -> ResultT:
        """Await the call inside the loop.

        Returns:
            ResultT: Its result.
        """
        return await work()

    try:
        return asyncio.run(_call())
    except (TempestError, AppException, BackupUploadError, OSError) as exc:
        typer.echo(f"error: {error_reason(exc)}", err=True)
        raise typer.Exit(1) from exc


def db_backup(
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help=(
            "Destination file. Defaults to <BACKUP_DIR>/<db>_<timestamp>.<ext>, "
            "with BACKUP_DIR=backups when the project does not set it. "
            "For Postgres the format is inferred from the extension: "
            ".dump → custom (pg_dump -Fc), .sql → plain."
        ),
    ),
    plain: bool | None = typer.Option(
        None,
        "--plain/--custom",
        help=(
            "Force the Postgres dump format instead of inferring from the "
            "extension. Ignored for SQLite."
        ),
    ),
    ship: bool = typer.Option(
        False,
        "--ship",
        help="Copy the dump to BACKUP_BUCKET too, whatever BACKUP_ENABLED says.",
    ),
    database_url: str | None = _DATABASE_URL_OPTION,
) -> None:
    """Dump the database to a file, and optionally to the backup bucket.

    PostgreSQL is dumped via ``pg_dump`` (custom ``-Fc`` by default, or
    plain ``.sql``); SQLite is copied. The written path is printed. With
    ``--ship``, a file named by ``--output`` is never deleted, and goes to the
    bucket under the default name, the one the retention recognizes.
    """
    url = _database_url(database_url)
    settings = _backup_settings()
    backup = _database_backup(url, settings)
    shipper = _shipper(backup, settings) if ship else None
    name: str | None = None
    if output is not None and backup.read_name(output.name, size=1) is None:
        name = backup._default_output(
            output.suffix == ".sql" if plain is None else plain
        ).name
    written = backup.backup(output, plain=plain)
    typer.echo(f"Backed up to {written}.")
    if shipper is None or settings is None:
        return
    keep_local = settings.BACKUP_KEEP_LOCAL or output is not None
    key = _reach(lambda: shipper.ship(written, name=name, keep_local=keep_local))
    typer.echo(f"Uploaded to {shipper.bucket}/{key}.")
    if not keep_local:
        typer.echo(f"Removed {written} (BACKUP_KEEP_LOCAL=false).")


def db_backups(
    remote: bool = typer.Option(
        False,
        "--remote",
        help="List the copies in BACKUP_BUCKET instead of BACKUP_DIR.",
    ),
    database_url: str | None = _DATABASE_URL_OPTION,
) -> None:
    """List this database's backups, oldest first."""
    settings = _backup_settings()
    backup = _database_backup(_database_url(database_url), settings)
    if remote:
        shipper = _shipper(backup, settings)
        lines = [f"{shipper.prefix}{item.name}" for item in _reach(shipper.stored)]
    else:
        lines = [str(backup.directory / item.name) for item in backup.stored()]
    for line in lines:
        typer.echo(line)
    if not lines:
        typer.echo("No backups found.", err=True)


def db_restore(
    source: Path | None = typer.Argument(
        None,
        help="Backup file to restore from (.dump → pg_restore, .sql → psql).",
    ),
    from_bucket: str | None = typer.Option(
        None,
        "--from-bucket",
        help="Object key (or file name) in BACKUP_BUCKET to download and restore.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Confirm: drops existing objects in the target DB before restoring.",
    ),
    no_clean: bool = typer.Option(
        False,
        "--no-clean",
        help="Apply the dump without dropping existing objects first.",
    ),
    database_url: str | None = _DATABASE_URL_OPTION,
) -> None:
    """Restore the database from a backup file or from the backup bucket.

    By default this is a clean restore — existing objects are dropped
    and recreated so the result is a faithful copy of the backup. Pass
    ``--no-clean`` to apply the dump on top of the current schema.
    """
    if (source is None) == (from_bucket is None):
        typer.echo("error: pass either a backup file or --from-bucket.", err=True)
        raise typer.Exit(2)
    if from_bucket is not None and from_bucket.endswith(".tar.gz"):
        typer.echo(
            "error: a .tar.gz is a folder archive, not a database dump.", err=True
        )
        raise typer.Exit(2)
    if not yes:
        typer.echo(
            "error: `db restore` overwrites the target database. Re-run with "
            "--yes once you have confirmed DATABASE_URL points at the right "
            "database.",
            err=True,
        )
        raise typer.Exit(2)
    url = _database_url(database_url)
    if source is not None:
        _database_backup(url, None).restore(source, clean=not no_clean)
        typer.echo(f"Restored from {source}.")
        return
    settings = _backup_settings()
    backup = _database_backup(url, settings)
    shipper = _shipper(backup, settings)
    key = from_bucket or ""
    with tempfile.TemporaryDirectory(prefix="tempest-restore-") as folder:
        fetched = _reach(lambda: shipper.fetch(key, Path(folder)))
        backup.restore(fetched, clean=not no_clean)
    typer.echo(f"Restored from {shipper.bucket}/{key}.")


__all__: list[str] = [
    "db_backup",
    "db_backups",
    "db_restore",
]
