"""Database backup / restore helpers driven from the CLI.

Wraps the canonical per-dialect tooling behind a single
:class:`DatabaseBackup` so ``tempest db backup`` / ``tempest db
restore`` work the same against the two databases the SDK supports:

* **PostgreSQL** (production) — shells out to ``pg_dump`` / ``pg_restore``
  (custom ``-Fc`` format) or ``psql`` (plain ``.sql``). The format is
  picked from the file extension: ``.dump`` → custom, ``.sql`` → plain.
* **SQLite** (development) — copies the database file. A restore
  overwrites the target file outright, which is inherently "clean".

The async driver suffix (``+asyncpg`` / ``+aiosqlite``) is stripped
before any tool runs. The Postgres password is passed via the
``PGPASSWORD`` environment variable rather than on the command line so
it never shows up in ``ps`` output.

:meth:`DatabaseBackup.backup_dir` archives a folder beside the dumps (local
uploads, usually) and :meth:`DatabaseBackup.prune` deletes what is past its
retention, both by the ``<stem>_<YYYYmmdd-HHMMSS>.<ext>`` name. A backup only
gets that name once it is complete.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.engine import make_url

from tempest_fastapi_sdk.db.migrations import _strip_async_driver
from tempest_fastapi_sdk.utils.datetime import utcnow

BACKUP_DIR_MODE: int = 0o700
"""Mode of a backup directory :meth:`DatabaseBackup.backup` creates."""

BACKUP_FILE_MODE: int = 0o600
"""Mode of every dump :meth:`DatabaseBackup.backup` writes.

A dump is a full copy of the database — password hashes, TOTP seeds,
refresh-token hashes — so it gets the same owner-only treatment the CLI
gives ``.env``, whatever the process umask is.
"""

BACKUP_DIRECTORY: str = "backups"
"""Directory a backup without an explicit output goes to."""

BACKUP_STAMP_FORMAT: str = "%Y%m%d-%H%M%S"
"""UTC timestamp in every default backup name, and what :meth:`prune` reads."""

PARTIAL_SUFFIX: str = ".partial"
"""Ends the name of a backup still being written, or left by a killed run."""

PARTIAL_GRACE: timedelta = timedelta(days=1)
"""How long :meth:`DatabaseBackup.prune` takes an incomplete file for a run
that may still be writing it."""

_STAMPED_NAME: re.Pattern[str] = re.compile(
    r"(?P<stem>.+)_(?P<stamp>\d{8}-\d{6})\.(?P<ext>dump|sql|sqlite|tar\.gz)"
    rf"(?P<partial>{re.escape(PARTIAL_SUFFIX)})?"
)


@dataclass(frozen=True, order=True)
class StoredBackup:
    """One of a database's own backups, in the directory or in a bucket.

    Attributes:
        taken_at (datetime): The UTC time in the name.
        name (str): The file name, which is also how its object key ends.
        kind (str): What it is a copy of: the database, or one folder.
        complete (bool): Whether it can be the last good copy. ``False`` for
            an empty file and for one a run never finished.
    """

    taken_at: datetime
    name: str
    kind: str
    complete: bool


def expired_backups(
    stored: list[StoredBackup], retention_days: int
) -> list[StoredBackup]:
    """Pick the backups past their retention, keeping the last good copies.

    Args:
        stored (list[StoredBackup]): Every backup of one place.
        retention_days (int): Age, in days, up to which backups stay.

    Returns:
        list[StoredBackup]: The ones to delete, oldest first. The newest
        complete backup of each kind is never among them, and an incomplete
        one only is after :data:`PARTIAL_GRACE`.

    Raises:
        ValueError: When ``retention_days`` is negative.
    """
    if retention_days < 0:
        raise ValueError("retention_days must be >= 0")
    ordered = sorted(stored)
    latest = {backup.kind: backup for backup in ordered if backup.complete}
    now = utcnow()
    cutoff = now - timedelta(days=retention_days)
    return [
        backup
        for backup in ordered
        if backup.taken_at < cutoff
        and backup is not latest.get(backup.kind)
        and (backup.complete or backup.taken_at < now - PARTIAL_GRACE)
    ]


def _label_in_name(label: str) -> str:
    """Write a folder's label so that it holds no dot and no slash.

    The dot separates the database from the folder in an archive's name, and
    either part may hold one: with the folder's escaped, ``app.prod.uploads``
    can only be ``uploads`` of the database ``app.prod``. Percent-encoding
    keeps two different labels different.

    Args:
        label (str): The label, or the folder's name.

    Returns:
        str: The label with ``%``, ``.`` and ``/`` percent-encoded.
    """
    return label.replace("%", "%25").replace(".", "%2E").replace("/", "%2F")


@contextmanager
def _written_whole(dest: Path, *, overwrite: bool) -> Iterator[Path]:
    """Yield the path to write a backup to, and name it ``dest`` at the end.

    The content goes to ``<dest>.partial`` and is renamed when the block
    succeeds: a run killed half way through leaves no file that looks like a
    finished backup. A ``dest`` that already exists is written in place, since
    it may be a link or a mounted file that a rename would replace.

    Args:
        dest (Path): The backup's final path.
        overwrite (bool): Whether an existing ``dest`` may be written over.

    Yields:
        Path: Where to write, already created owner-only.

    Raises:
        FileExistsError: Without ``overwrite``, when ``dest`` exists or
            another run is writing it.
    """
    if os.path.lexists(dest) and overwrite:
        target = dest
        _open_backup_file(target)
    else:
        target = dest.with_name(dest.name + PARTIAL_SUFFIX)
        _open_backup_file(target, exclusive=not overwrite)
    try:
        if target != dest and not overwrite and os.path.lexists(dest):
            raise FileExistsError(f"{dest} already exists")
        yield target
        if target != dest:
            target.replace(dest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _open_backup_file(dest: Path, *, exclusive: bool = False) -> None:
    """Create ``dest`` empty and owner-only before anything is written.

    The parent directory is created with :data:`BACKUP_DIR_MODE` when
    missing (an existing directory keeps its mode). The file is created
    with :data:`BACKUP_FILE_MODE`, and an existing file is truncated and
    restricted, so the dump never exists, even for a moment, with the
    umask's wider mode.

    Args:
        dest (Path): The backup file about to be written.
        exclusive (bool): Refuse a file that is already there.

    Raises:
        FileExistsError: With ``exclusive``, when ``dest`` exists.
    """
    dest.parent.mkdir(parents=True, exist_ok=True, mode=BACKUP_DIR_MODE)
    disposition = os.O_EXCL if exclusive else os.O_TRUNC
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | disposition, BACKUP_FILE_MODE)
    os.close(fd)
    dest.chmod(BACKUP_FILE_MODE)


class BackupToolMissingError(RuntimeError):
    """Raised when a required CLI tool (pg_dump/pg_restore/psql) is absent."""


class UnsupportedBackupBackendError(RuntimeError):
    """Raised when the database dialect has no backup strategy."""


def _require_tool(name: str) -> str:
    """Return the absolute path to ``name`` or raise if it is not on PATH.

    Args:
        name (str): The executable to locate (e.g. ``"pg_dump"``).

    Returns:
        str: The resolved absolute path.

    Raises:
        BackupToolMissingError: When the tool is not installed.
    """
    path = shutil.which(name)
    if path is None:
        raise BackupToolMissingError(
            f"{name!r} not found on PATH. Install the PostgreSQL client tools "
            "to back up / restore a Postgres database."
        )
    return path


def _run(args: list[str], *, env: dict[str, str] | None = None) -> None:
    """Run a subprocess, raising with captured stderr on failure.

    Args:
        args (list[str]): The command and its arguments (no shell).
        env (dict[str, str] | None): Extra environment overrides merged
            over ``os.environ``.

    Raises:
        RuntimeError: When the process exits non-zero. The message
            carries the tool's stderr so the caller sees the real cause.
    """
    merged = {**os.environ, **(env or {})}
    result = subprocess.run(
        args,
        env=merged,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        tool = Path(args[0]).name
        raise RuntimeError(
            f"{tool} failed (exit {result.returncode}): "
            f"{result.stderr.strip() or result.stdout.strip()}"
        )


def _run_to_file(
    args: list[str],
    dest: Path,
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Run a subprocess and write its stdout to ``dest``.

    Used by the Docker path, where the dump is produced **inside** the
    container and has to cross back as a stream — there is no shared
    filesystem to write to.

    Args:
        args (list[str]): The command and its arguments (no shell).
        dest (Path): File to write the captured stdout to.
        env (dict[str, str] | None): Extra environment overrides.

    Raises:
        RuntimeError: When the process exits non-zero. ``dest`` is
            removed first, so a failed run never leaves a truncated dump
            that looks like a successful one.
    """
    merged = {**os.environ, **(env or {})}
    with dest.open("wb") as handle:
        result = subprocess.run(
            args,
            env=merged,
            stdout=handle,
            stderr=subprocess.PIPE,
            check=False,
        )
    if result.returncode != 0:
        dest.unlink(missing_ok=True)
        tool = Path(args[0]).name
        raise RuntimeError(
            f"{tool} failed (exit {result.returncode}): "
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )


def _run_from_file(
    args: list[str],
    source: Path,
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Run a subprocess with ``source`` piped into its stdin.

    The restore half of :func:`_run_to_file`: the dump lives on this host
    and the tool that reads it runs in the container, so it is streamed in
    rather than copied with ``docker cp`` — nothing to clean up inside the
    container afterwards, and no window where a copy sits there half
    written.

    Args:
        args (list[str]): The command and its arguments (no shell).
        source (Path): File to feed to the process's stdin.
        env (dict[str, str] | None): Extra environment overrides.

    Raises:
        RuntimeError: When the process exits non-zero.
    """
    merged = {**os.environ, **(env or {})}
    with source.open("rb") as handle:
        result = subprocess.run(
            args,
            env=merged,
            stdin=handle,
            capture_output=True,
            check=False,
        )
    if result.returncode != 0:
        tool = Path(args[0]).name
        raise RuntimeError(
            f"{tool} failed (exit {result.returncode}): "
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )


class DatabaseBackup:
    """Per-dialect database backup / restore over a single URL.

    All methods are synchronous because the underlying tools are sync
    processes / file copies. Call them from a CLI command or, if needed
    from async code, via ``asyncio.to_thread``.

    Attributes:
        url (str): The sync-flavored database URL (async driver stripped).
        backend (str): The detected backend (``"postgresql"`` /
            ``"sqlite"``).
        docker_container (str | None): The container the Postgres tools run in.
        directory (Path): Where backups without an explicit output go.
    """

    def __init__(
        self,
        database_url: str,
        *,
        docker_container: str | None = None,
        directory: Path | None = None,
    ) -> None:
        """Initialize from a (possibly async) database URL.

        Args:
            database_url (str): The application's ``DATABASE_URL``. The
                async driver suffix is stripped automatically.
            docker_container (str | None): Run the Postgres tooling
                **inside** this container via ``docker exec`` instead of
                on this host. Set it when the database runs as its own
                container: the image already carries the ``pg_dump`` that
                matches its server, so the application image does not need
                ``postgresql-client`` pinned to a compatible version just
                for a nightly job. Ignored for SQLite, which is a file
                copy either way.
            directory (Path | None): Where backups without an explicit
                output go, and what :meth:`prune` reads by default. ``None``
                is ``backups/`` in the working directory.
        """
        self.url: str = _strip_async_driver(database_url)
        self.backend: str = make_url(self.url).get_backend_name()
        self.docker_container: str | None = docker_container
        self.directory: Path = (
            directory if directory is not None else Path(BACKUP_DIRECTORY)
        )

    def _pg_conn(
        self,
        *,
        include_host: bool = True,
    ) -> tuple[list[str], dict[str, str]]:
        """Build ``pg_*`` connection flags + a password env from the URL.

        Args:
            include_host (bool): Emit ``-h``/``-p``. Dropped in Docker
                mode, where the tool runs **inside** the database
                container and reaches the server over its local socket —
                the URL's host and port describe how the *application*
                reaches it from outside, which is not a route that exists
                in there.

        Returns:
            tuple[list[str], dict[str, str]]: ``(args, env)`` where
            ``args`` carries ``-h/-p/-U/-d`` and ``env`` carries
            ``PGPASSWORD`` (empty when the URL has no password).
        """
        parsed = make_url(self.url)
        args: list[str] = []
        if include_host and parsed.host:
            args += ["-h", parsed.host]
        if include_host and parsed.port:
            args += ["-p", str(parsed.port)]
        if parsed.username:
            args += ["-U", parsed.username]
        if parsed.database:
            args += ["-d", parsed.database]
        env: dict[str, str] = {}
        if parsed.password:
            env["PGPASSWORD"] = parsed.password
        return args, env

    def _stem(self) -> str:
        """Return the database's part of a default backup name.

        Returns:
            str: The SQLite file's stem, or the PostgreSQL database name.
        """
        database = make_url(self.url).database or "database"
        return Path(database).stem if self.backend == "sqlite" else database

    def _default_output(self, plain: bool) -> Path:
        """Compute the default ``<directory>/<db>_<timestamp>.<ext>`` path.

        Args:
            plain (bool): Whether a plain ``.sql`` dump is being written
                (Postgres only; ignored for SQLite).

        Returns:
            Path: The default output path. The parent directory is the
            caller's responsibility to create.
        """
        ext = "sql" if plain else "dump"
        if self.backend == "sqlite":
            ext = "sqlite"
        stamp = utcnow().strftime(BACKUP_STAMP_FORMAT)
        return self.directory / f"{self._stem()}_{stamp}.{ext}"

    def backup(self, output: Path | None = None, *, plain: bool | None = None) -> Path:
        """Dump the database to ``output`` and return the written path.

        Args:
            output (Path | None): Destination file. When ``None``, a
                timestamped path under :attr:`directory` is used. The parent
                directory is created if missing.
            plain (bool | None): Postgres format override. ``True`` forces
                a plain ``.sql`` dump, ``False`` forces custom ``-Fc``.
                When ``None``, the format is inferred from ``output``'s
                extension (``.sql`` → plain, else custom). Ignored for
                SQLite.

        Returns:
            Path: The path the backup was written to. The file is created
            owner-only (:data:`BACKUP_FILE_MODE`), and a directory this
            call creates for it is :data:`BACKUP_DIR_MODE`.

        Raises:
            UnsupportedBackupBackendError: For an unsupported dialect.
            BackupToolMissingError: When ``pg_dump`` is not installed.
            RuntimeError: When the dump process fails or the SQLite file
                is missing / in-memory.

        Notes:
            The dialect, the required tooling and the source are validated
            **before** the destination directory is created, so a failed
            backup never leaves an empty directory behind for someone to
            mistake for a successful run. The dump is written to
            ``<output>.partial`` and renamed once complete, unless ``output``
            already exists, which is written in place. A failure removes the
            partial file.
        """
        if plain is None:
            plain = output is not None and output.suffix == ".sql"
        dest = output or self._default_output(plain)

        if self.backend == "postgresql":
            fmt = [] if plain else ["-Fc"]
            if self.docker_container is not None:
                prefix, conn, env = self._docker_pg("pg_dump")
                with _written_whole(dest, overwrite=True) as target:
                    _run_to_file([*prefix, *fmt, *conn], target, env=env)
            else:
                tool = _require_tool("pg_dump")
                conn, env = self._pg_conn()
                with _written_whole(dest, overwrite=True) as target:
                    _run([tool, *fmt, "-f", str(target), *conn], env=env)
        elif self.backend == "sqlite":
            source = self._sqlite_path()
            if not source.is_file():
                raise RuntimeError(f"SQLite database file not found: {source}")
            with _written_whole(dest, overwrite=True) as target:
                shutil.copyfile(source, target)
        else:
            raise UnsupportedBackupBackendError(
                f"backup is not supported for backend {self.backend!r}."
            )
        return dest

    def backup_dir(
        self, path: Path, output: Path | None = None, *, label: str | None = None
    ) -> Path:
        """Archive a folder as ``.tar.gz`` and return the written path.

        For files the database only points at, such as local uploads. The
        folder goes in whole, under its own name, so ``tar -xzf`` recreates
        it; a symlink inside it is stored as a symlink, and a ``path`` that
        is itself one is followed.

        Args:
            path (Path): The folder to archive.
            output (Path | None): Destination file. When ``None``, it is
                ``<directory>/<db>.<label>_<timestamp>.tar.gz``: the database's
                name goes first so that :meth:`prune` recognizes its own
                archives in a directory several services share.
            label (str | None): What tells this folder from the others in the
                name, and in :meth:`prune`, which keeps the last archive of
                each label. ``None`` is the folder's name; give one when two
                folders share it (``a/uploads`` and ``b/uploads``). A ``%``,
                ``.`` or ``/`` in it is percent-encoded.

        Returns:
            Path: The path the archive was written to, created owner-only
            like a dump.

        Raises:
            NotADirectoryError: When ``path`` is not a folder.
            FileExistsError: When the destination exists, which two folders
                of the same name archived in the same second reach. Nothing
                is overwritten.
            ValueError: When ``label`` is blank, or the archive would be
                written inside the folder it archives, so that each run would
                pack the previous ones.
            OSError: When a file cannot be read, or shrinks or disappears
                while being archived. The partial archive is removed.
        """
        if not path.is_dir():
            raise NotADirectoryError(f"not a folder: {path}")
        name = Path(os.path.abspath(path)).name
        if label is not None and not label.strip():
            raise ValueError("label must not be blank")
        kind = _label_in_name(label if label is not None else name)
        stamp = utcnow().strftime(BACKUP_STAMP_FORMAT)
        dest = output or (self.directory / f"{self._stem()}.{kind}_{stamp}.tar.gz")
        source = path.resolve()
        if dest.resolve().is_relative_to(source):
            raise ValueError(f"{dest} is inside {path}, the folder being archived")
        if os.path.lexists(dest):
            raise FileExistsError(
                f"{dest} already exists; give each folder of the same name its "
                f"own `label`"
            )
        with (
            _written_whole(dest, overwrite=False) as target,
            tarfile.open(target, "w:gz") as archive,
        ):
            archive.add(source, arcname=name)
        return dest

    def prune(
        self, retention_days: int, *, directory: Path | None = None
    ) -> list[Path]:
        """Delete this database's backups older than ``retention_days``.

        Only names this class writes by default are considered: dumps
        (``<db>_<timestamp>.dump`` / ``.sql`` / ``.sqlite``) and
        :meth:`backup_dir` archives (``<db>.<label>_<timestamp>.tar.gz``).
        Files of a database with another name, and anything named by hand, are
        never touched; two databases with the **same** name need a directory
        each. The age comes from the timestamp in the name, so a copy that
        reset the file's modification time does not make an old dump young.

        The most recent backup of each kind (the dumps, and each label)
        always stays, however old: a job that stopped running weeks ago must
        not end with its last good copy deleted. An empty file, or one a
        killed run left as ``.partial``, is not a backup: it does not count as
        the most recent, and goes once it is past the retention and at least
        a day old.

        Args:
            retention_days (int): Age, in days, up to which backups stay.
                ``0`` keeps only the most recent of each kind.
            directory (Path | None): Where the backups are. ``None`` is
                :attr:`directory`; one that does not exist has nothing to
                prune. Subdirectories are not searched.

        Returns:
            list[Path]: The files deleted, oldest first.

        Raises:
            ValueError: When ``retention_days`` is negative.
        """
        if retention_days < 0:
            raise ValueError("retention_days must be >= 0")
        folder = directory if directory is not None else self.directory
        expired = [
            folder / backup.name
            for backup in expired_backups(self.stored(folder), retention_days)
        ]
        for file in expired:
            file.unlink(missing_ok=True)
        return expired

    def stored(self, directory: Path | None = None) -> list[StoredBackup]:
        """List this database's own backups in a directory.

        Args:
            directory (Path | None): Where to look. ``None`` is
                :attr:`directory`.

        Returns:
            list[StoredBackup]: What :meth:`prune` considers, oldest first.
            Empty when the directory does not exist.
        """
        folder = directory if directory is not None else self.directory
        if not folder.is_dir():
            return []
        return sorted(
            backup
            for file in folder.iterdir()
            if self.read_name(file.name, size=1) is not None
            and file.is_file()
            and (backup := self.read_name(file.name, size=file.stat().st_size))
            is not None
        )

    def read_name(self, name: str, *, size: int) -> StoredBackup | None:
        """Read a file name, when it is one of this database's backups.

        Args:
            name (str): The file name, or the last part of an object key.
            size (int): Its size in bytes; an empty one is not complete.

        Returns:
            StoredBackup | None: What the name says, or ``None`` when it is
            not one this class would have written by default for this
            database.
        """
        match = _STAMPED_NAME.fullmatch(name)
        if match is None:
            return None
        database = kind = match["stem"]
        if match["ext"] == "tar.gz":
            database, _, _ = kind.rpartition(".")
        if database != self._stem():
            return None
        try:
            taken_at = datetime.strptime(match["stamp"], BACKUP_STAMP_FORMAT)
        except ValueError:
            return None
        return StoredBackup(
            taken_at=taken_at.replace(tzinfo=UTC),
            name=name,
            kind=kind,
            complete=match["partial"] is None and size > 0,
        )

    def restore(self, source: Path, *, clean: bool = True) -> None:
        """Restore the database from ``source``.

        ``clean`` has no separate meaning for SQLite: the restore overwrites
        the database file, which is inherently a clean replacement.

        Args:
            source (Path): The backup file. For Postgres the format is
                inferred from the extension (``.sql`` → ``psql``, else
                ``pg_restore``).
            clean (bool): When ``True`` (default), drop existing objects
                before recreating so the restore is a faithful copy. For
                Postgres custom this uses ``pg_restore --clean
                --if-exists``; for plain it drops/recreates the ``public``
                schema first; for SQLite the target file is overwritten.

        Raises:
            FileNotFoundError: When ``source`` does not exist.
            UnsupportedBackupBackendError: For an unsupported dialect.
            BackupToolMissingError: When the required tool is absent.
            RuntimeError: When the restore process fails.
        """
        if not source.is_file():
            raise FileNotFoundError(f"backup file not found: {source}")

        if self.backend == "postgresql":
            self._pg_restore(source, clean=clean)
        elif self.backend == "sqlite":
            self._sqlite_copy(source, self._sqlite_path())
        else:
            raise UnsupportedBackupBackendError(
                f"restore is not supported for backend {self.backend!r}."
            )

    def _docker_pg(self, tool: str) -> tuple[list[str], list[str], dict[str, str]]:
        """Build the ``docker exec`` prefix for a Postgres tool.

        ``PGPASSWORD`` is forwarded by **name** (``-e PGPASSWORD``), not by
        value: Docker copies it from this process's environment, so the
        password never appears in the container's command line, where any
        ``ps`` on the host would show it.

        Args:
            tool (str): The tool to run inside the container
                (``pg_dump`` / ``pg_restore`` / ``psql``).

        Returns:
            tuple[list[str], list[str], dict[str, str]]: The command
            prefix, the connection flags (no ``-h``/``-p``), and the env
            carrying ``PGPASSWORD``.

        Raises:
            BackupToolMissingError: When the ``docker`` CLI is absent.
        """
        docker = _require_tool("docker")
        conn, env = self._pg_conn(include_host=False)
        assert self.docker_container is not None, "guarded by the caller"
        prefix = [
            docker,
            "exec",
            "-i",
            "-e",
            "PGPASSWORD",
            self.docker_container,
            tool,
        ]
        return prefix, conn, env

    def _pg_restore_docker(self, source: Path, *, clean: bool) -> None:
        """Restore a dump by streaming it into the database container.

        Args:
            source (Path): The dump file on this host (``.sql`` → plain,
                else custom).
            clean (bool): Drop existing objects first when ``True``.
        """
        if source.suffix == ".sql":
            prefix, conn, env = self._docker_pg("psql")
            if clean:
                _run(
                    [
                        *prefix,
                        *conn,
                        "-v",
                        "ON_ERROR_STOP=1",
                        "-c",
                        "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;",
                    ],
                    env=env,
                )
            _run_from_file(
                [*prefix, *conn, "-v", "ON_ERROR_STOP=1"],
                source,
                env=env,
            )
            return
        prefix, conn, env = self._docker_pg("pg_restore")
        clean_flags = ["--clean", "--if-exists"] if clean else []
        _run_from_file([*prefix, "--no-owner", *clean_flags, *conn], source, env=env)

    def _pg_restore(self, source: Path, *, clean: bool) -> None:
        """Restore a Postgres dump, dispatching on the file format.

        Args:
            source (Path): The dump file (``.sql`` → plain, else custom).
            clean (bool): Drop existing objects first when ``True``.
        """
        if self.docker_container is not None:
            self._pg_restore_docker(source, clean=clean)
            return
        conn, env = self._pg_conn()
        if source.suffix == ".sql":
            psql = _require_tool("psql")
            if clean:
                _run(
                    [
                        psql,
                        *conn,
                        "-v",
                        "ON_ERROR_STOP=1",
                        "-c",
                        "DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;",
                    ],
                    env=env,
                )
            _run([psql, *conn, "-v", "ON_ERROR_STOP=1", "-f", str(source)], env=env)
        else:
            pg_restore = _require_tool("pg_restore")
            clean_flags = ["--clean", "--if-exists"] if clean else []
            _run(
                [pg_restore, "--no-owner", *clean_flags, *conn, str(source)],
                env=env,
            )

    def _sqlite_path(self) -> Path:
        """Return the on-disk path of the SQLite database.

        Returns:
            Path: The database file path.

        Raises:
            RuntimeError: When the URL points at an in-memory database.
        """
        database = make_url(self.url).database
        if not database or database == ":memory:":
            raise RuntimeError("cannot back up an in-memory SQLite database.")
        return Path(database)

    @staticmethod
    def _sqlite_copy(src: Path, dest: Path) -> None:
        """Copy a SQLite database file, preserving metadata.

        Args:
            src (Path): Source file.
            dest (Path): Destination file.

        Raises:
            RuntimeError: When the source file is missing.
        """
        if not src.is_file():
            raise RuntimeError(f"SQLite database file not found: {src}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


__all__: list[str] = [
    "BackupToolMissingError",
    "DatabaseBackup",
    "StoredBackup",
    "UnsupportedBackupBackendError",
    "expired_backups",
]
