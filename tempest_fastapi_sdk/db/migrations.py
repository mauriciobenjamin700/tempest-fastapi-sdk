"""Alembic command wrappers and environment-init helpers."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.db._destructive_ops import (
    read_destructive_approval,
    scan_destructive_ops,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    AUTOGENERATE_MARKERS as AUTOGENERATE_MARKERS,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    MISSING_DATABASE_URL_MESSAGE as MISSING_DATABASE_URL_MESSAGE,
)
from tempest_fastapi_sdk.db._migrations_commands import _AlembicCommands
from tempest_fastapi_sdk.db._migrations_commands import (
    _ascii_message as _ascii_message,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _finalize_revision_file as _finalize_revision_file,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _has_application_tables as _has_application_tables,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _read_current_revision as _read_current_revision,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _read_on_async_bind as _read_on_async_bind,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _read_on_bind as _read_on_bind,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _refuse_running_loop as _refuse_running_loop,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _resolve_runtime_database_url as _resolve_runtime_database_url,
)
from tempest_fastapi_sdk.db._migrations_commands import (
    _strip_async_driver as _strip_async_driver,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager


logger: logging.Logger = logging.getLogger(__name__)


class DestructiveMigrationError(RuntimeError):
    """Raised when a pending migration would drop a table/column/constraint.

    :meth:`AlembicHelper.safe_upgrade` raises this instead of running the
    migration, unless each offending revision declares a non-empty
    ``destructive: str = "<reason>"`` marker at module scope or the caller
    passes ``force=True``. Carries the list of offending
    ``(revision, operation)`` pairs so the caller can log exactly what was
    blocked.

    Attributes:
        offences (list[tuple[str, str]]): ``(revision_id, operation)``
            pairs that tripped the guard.
    """

    def __init__(self, offences: list[tuple[str, str]]) -> None:
        """Initialize.

        Args:
            offences (list[tuple[str, str]]): The blocked operations as
                ``(revision_id, operation)`` pairs.
        """
        self.offences: list[tuple[str, str]] = offences
        revs = ", ".join(dict.fromkeys(rev for rev, _ in offences))
        detail = ", ".join(f"{rev}: {op}" for rev, op in offences)
        super().__init__(
            f"refusing to run destructive migration(s) ({revs}) without approval "
            f"or force=True: {detail}. If intentional, add "
            'destructive: str = "<reason>" to the revision module, or pass force=True.'
        )


class AmbiguousBaseRevisionError(RuntimeError):
    """Raised when a migration tree has no single root to adopt at.

    :meth:`AlembicHelper.base_revision` needs exactly one base. Zero means
    the project has no revisions yet, so there is nothing to stamp; more
    than one means the tree was merged from independent roots and only a
    human knows which one describes the schema already on disk.

    Attributes:
        bases (list[str]): The roots Alembic reported.
    """

    def __init__(self, bases: list[str]) -> None:
        """Initialize.

        Args:
            bases (list[str]): The roots Alembic reported.
        """
        self.bases: list[str] = bases
        super().__init__(f"expected exactly one base revision, found {bases or 'none'}")


class SchemaSyncOutcomeEnum(BaseStrEnum):
    """What :meth:`AlembicHelper.sync_schema` did.

    Attributes:
        NO_MIGRATIONS (str): The project has no revisions yet, so the
            database was left alone.
        ADOPTED (str): A schema that predates Alembic was stamped at the
            base revision and then upgraded.
        SYNCED (str): The ordinary path — the database was already under
            Alembic (or empty) and was upgraded to head.
    """

    NO_MIGRATIONS = "no_migrations"
    ADOPTED = "adopted"
    SYNCED = "synced"


def _upgrade_section(source: str) -> str:
    """Return the ``def upgrade()`` body slice of a migration's source.

    Slices from ``def upgrade`` up to the next ``def downgrade`` so a
    ``drop_*`` call in the (expected) downgrade path never counts as a
    destructive upgrade.

    Args:
        source (str): The full migration module source.

    Returns:
        str: The upgrade-function slice, or the whole source when the
        markers are not found.
    """
    start = source.find("def upgrade")
    if start == -1:
        return source
    end = source.find("def downgrade", start)
    return source[start:] if end == -1 else source[start:end]


def require_sqlite_foreign_keys_off(connection: Connection) -> None:
    """Refuse to migrate SQLite on a connection that enforces foreign keys.

    Alembic's batch mode is how a SQLite migration alters a table: it
    creates a copy with the new shape, copies the rows, drops the
    original and renames the copy. With ``PRAGMA foreign_keys=ON`` that
    ``DROP TABLE`` performs the foreign-key actions of the dropped
    table. Measured with Alembic 1.19.1 and SQLite 3.47.1:
    ``batch_alter_table("org", recreate="always")`` adding one nullable
    column to a parent whose children reference it with
    ``ON DELETE CASCADE`` took the child table from 3 rows to 0, and no
    statement raised.

    The engines the generated ``env.py`` and :class:`AlembicHelper` build
    never turn enforcement on, so only a connection the caller hands over
    as ``config.attributes["connection"]`` can carry it — typically one
    taken from an :class:`~tempest_fastapi_sdk.db.AsyncDatabaseManager`,
    which enforces foreign keys by default. The generated ``env.py``
    calls this before running migrations on such a connection.

    Reads the pragma through the raw driver cursor, so the check neither
    opens a transaction nor changes how Alembic sees the connection. Any
    backend other than SQLite returns immediately.

    Args:
        connection (Connection): The connection migrations are about to
            run on.

    Raises:
        RuntimeError: When ``connection`` is SQLite and
            ``PRAGMA foreign_keys`` answers ``1``.
    """
    if connection.dialect.name != "sqlite":
        return
    cursor = connection.connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys")
        row = cursor.fetchone()
    finally:
        cursor.close()
    if row is None or not row[0]:
        return
    raise RuntimeError(
        "refusing to run migrations on a SQLite connection with "
        "PRAGMA foreign_keys=ON: Alembic batch mode recreates tables, and "
        "dropping the old copy of a parent table runs ON DELETE CASCADE on "
        "its children, deleting their rows without an error. Hand env.py a "
        "connection from an engine that does not enforce foreign keys — "
        "AsyncDatabaseManager(url, sqlite_foreign_keys=False), or a plain "
        "create_async_engine(url) — or let AlembicHelper / the alembic CLI "
        "open their own. PRAGMA foreign_keys=OFF cannot fix an open "
        "connection: SQLite ignores it inside a transaction."
    )


def _here_relative(directory: str, ini_path: Path) -> str:
    """Express ``directory`` relative to the ini, through ``%(here)s``.

    Alembic substitutes ``%(here)s`` with the directory of the ini file,
    so a path written this way resolves the same from any working
    directory. ``directory`` itself is relative to the working directory
    (that is where ``alembic init`` creates it), so it is resolved first.

    Args:
        directory (str): The script directory, as handed to :meth:`init`.
        ini_path (Path): Where the ini is written.

    Returns:
        str: ``directory`` unchanged when absolute; otherwise
        ``%(here)s`` joined with its POSIX path relative to the ini.
    """
    if Path(directory).is_absolute():
        return directory
    relative = os.path.relpath(Path(directory).resolve(), ini_path.parent.resolve())
    if relative == ".":
        return "%(here)s"
    return f"%(here)s/{Path(relative).as_posix()}"


class AlembicHelper(_AlembicCommands):
    """High-level wrapper around the Alembic command surface.

    Encapsulates a single ``alembic.ini`` configuration and exposes
    the operations that matter for day-to-day work — upgrade,
    downgrade, revision authoring, schema-vs-models check — without
    leaking Alembic internals into application code.

    Alembic itself is synchronous, and the SDK's ``env.py`` drives the
    async engine with ``asyncio.run``, so the plain methods are for CLI
    scripts and other code with no event loop running. Code that already
    runs on a loop — a FastAPI lifespan, an admin endpoint — awaits the
    ``*_async`` counterpart instead (:meth:`upgrade_async`,
    :meth:`sync_schema_async`, ...). Each one runs the sync method in a
    worker thread, which has no loop of its own, so ``asyncio.run`` inside
    ``env.py`` works there and the caller's loop keeps serving while the
    migration runs. A sync method that would execute ``env.py`` called from
    a running loop raises a ``RuntimeError`` naming its ``_async``
    counterpart, instead of failing inside Alembic.

    The worker thread is chosen over running the migration on the caller's
    loop through ``AsyncConnection.run_sync`` (Alembic's connection-sharing
    recipe) because it works with every ``env.py`` already generated: that
    recipe needs an ``env.py`` that reads ``config.attributes["connection"]``,
    and the template only learned to in the release that added these
    methods. The template now supports both, so code that must reuse its
    own connection still can — see the migrations recipe.

    Attributes:
        config_path (str): Path to the ``alembic.ini`` configuration.
    """

    def __init__(
        self,
        config_path: str = "alembic.ini",
        *,
        db_url: str | None = None,
    ) -> None:
        """Initialize the helper.

        Args:
            config_path (str): Path to ``alembic.ini``. Resolved
                relative to the current working directory.
            db_url (str | None): If provided, overrides
                ``sqlalchemy.url`` from the ``.ini`` file. Useful
                when the URL must come from settings/environment
                rather than the ini.
        """
        self.config_path: str = config_path
        self._db_url_override: str | None = db_url

    def init(
        self,
        directory: str = "alembic",
        *,
        metadata_module: str | None = None,
        metadata_attr: str = "BaseModel",
        db_url: str = "sqlite+aiosqlite:///./app.db",
    ) -> None:
        """Scaffold a new Alembic environment in ``directory``.

        Wraps ``alembic init -t async`` and then overwrites the
        generated ``env.py`` with the SDK's template: the metadata
        import and one call to
        :func:`~tempest_fastapi_sdk.db.alembic_env.run_alembic_env`,
        which sets ``compare_type`` / ``compare_server_default``, batch
        mode for SQLite and the revision hooks. The file carries no
        ``alembic`` import, so it sorts the same under any ruff
        first-party configuration.

        Four details of the scaffold are deliberate:

        * The ini is pre-seeded at :attr:`config_path` before calling
          ``command.init``, because Alembic writes it wherever
          ``config.config_file_name`` points — seeding is what makes
          the file land where this helper later expects to find it.
        * The ini Alembic wrote is then **replaced** by the SDK layout
          (logger sections, ``file_template``, UTC timestamps), with
          ``sqlalchemy.url`` left empty so credentials never enter
          version control. The companion ``env.py`` template resolves
          the URL at runtime from ``DATABASE_URL`` (or
          ``src.core.settings``) and injects it back into the config
          before the engine is built; pass ``db_url=`` on the
          constructor to override for a one-off (CI smoke, scripted
          migrations).
        * Both paths in the ini are anchored on ``%(here)s``, the
          directory holding the ini: ``script_location =
          %(here)s/alembic`` and ``prepend_sys_path = %(here)s``. The bare
          ``alembic`` CLI (``uv run alembic downgrade -1``) imports the
          project's metadata module without the ``tempest`` CLI, and a
          lifespan that passes the ini's absolute path works whatever
          directory the process was started from — with ``alembic`` and
          ``.`` (up to v0.312.x) it only worked from the project root
          (#519). An absolute ``directory`` is written as given.
          ``path_separator = os`` comes with it:
          without it Alembic 1.19.1 emits a ``DeprecationWarning`` about
          the legacy splitting of ``prepend_sys_path``, which a
          ``-W error`` run turns into a failure.
        * ``[post_write_hooks]`` runs ``ruff format`` **then**
          ``ruff check --fix`` over every generated revision, so the
          files autogenerate emits — long ``sa.Column`` lines, trailing
          whitespace in the header when ``down_revision`` is ``None``
          — are lint-clean out of the box. The order matters: the
          formatter wraps over-length lines (E501) and strips trailing
          whitespace (W291), so running the linter first would report
          errors the formatter is about to fix on the next hook.
          ``--quiet`` keeps the second pass silent when nothing
          actionable remains. The hook is Alembic's ``module`` type
          pointing at ``tempest_fastapi_sdk.db._ruff_post_write``,
          which looks ruff up first (next to the interpreter, then on
          ``PATH``) and skips silently without one, so a ``[cli-ops]``
          install without ruff creates the revision unformatted
          instead of printing ``ruff: command not found`` (#883).

        The generated ini also carries **no**
        ``[loggers]``/``[handlers]``/``[formatters]`` sections, which is
        the one omission worth explaining. ``env.py`` runs inside the
        host application process, where ``configure_logging`` has
        already set up Python's logging tree. Shipping the stock
        ``[logger_root] level = WARN handlers = console`` block would
        make ``fileConfig(alembic.ini)`` reset the root logger to WARN
        plus a stderr handler, silencing the SDK's 500 handler, the
        ``/logs`` writer and every JSON record the app emits. The
        companion ``env.py`` still calls ``fileConfig`` — guarded on the
        section being present — so a project that deliberately re-adds a
        ``[loggers]`` block keeps working.

        Args:
            directory (str): Target directory for ``versions/`` and
                ``env.py``. Created if missing.
            metadata_module (str | None): Dotted module path that
                exposes the SQLAlchemy metadata (e.g. ``"app.db"``).
                When ``None``, the env.py is left with
                ``target_metadata = None`` so the user can wire it
                manually.
            metadata_attr (str): Name of the attribute inside
                ``metadata_module`` whose ``.metadata`` is used as
                the autogenerate target. Defaults to ``"BaseModel"``.
            db_url (str): Value to write under ``sqlalchemy.url`` in
                the generated ``alembic.ini``. Replace later via
                env-var injection or by passing ``db_url`` to the
                constructor.
        """
        ini_path = Path(self.config_path)
        ini_path.parent.mkdir(parents=True, exist_ok=True)
        config = Config(str(ini_path))
        config.set_main_option("script_location", directory)
        config.set_main_option("sqlalchemy.url", db_url)
        command.init(config, directory, template="async")

        templates = resources.files("tempest_fastapi_sdk.db._alembic_templates")
        (Path(directory) / "script.py.mako").write_text(
            templates.joinpath("script.py.mako").read_text(encoding="utf-8"),
            encoding="utf-8",
        )

        env_py = Path(directory) / "env.py"
        template_text = (
            resources.files("tempest_fastapi_sdk.db._alembic_templates")
            .joinpath("env.py.template")
            .read_text(encoding="utf-8")
        )

        if metadata_module is None:
            metadata_import = "\n"
            target_metadata = "None"
        else:
            metadata_import = f"\nfrom {metadata_module} import {metadata_attr}\n\n"
            target_metadata = f"{metadata_attr}.metadata"
        env_py.write_text(
            template_text.replace("__METADATA_IMPORT__\n", metadata_import).replace(
                "__TARGET_METADATA__", target_metadata
            ),
            encoding="utf-8",
        )

        ini_lines = [
            "[alembic]",
            f"script_location = {_here_relative(directory, ini_path)}",
            "prepend_sys_path = %(here)s",
            "path_separator = os",
            "sqlalchemy.url = ",
            (
                "file_template = "
                "%%(year)d_%%(month).2d_%%(day).2d_"
                "%%(hour).2d%%(minute).2d-%%(rev)s_%%(slug)s"
            ),
            "timezone = UTC",
            "",
            "[post_write_hooks]",
            "hooks = ruff",
            "ruff.type = module",
            "ruff.module = tempest_fastapi_sdk.db._ruff_post_write",
            "ruff.options = REVISION_SCRIPT_FILENAME",
            "",
        ]
        ini_path.write_text("\n".join(ini_lines), encoding="utf-8")

    def _scan_pending_revisions(
        self, revision: str = "head"
    ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """Return unapproved destructive offences and approved revisions."""
        script = ScriptDirectory.from_config(self.config)
        current = self.current()
        offences: list[tuple[str, str]] = []
        approvals: list[tuple[str, str]] = []
        for revobj in script.iterate_revisions(revision, current):
            try:
                source = Path(revobj.path).read_text(encoding="utf-8")
            except OSError:  # pragma: no cover - unreadable revision file
                continue
            try:
                found = scan_destructive_ops(source)
                reason = read_destructive_approval(source)
            except SyntaxError:
                continue
            if not found:
                continue
            if reason is not None:
                approvals.append((revobj.revision, reason))
                continue
            for label in found:
                offences.append((revobj.revision, label))
        return offences, approvals

    def pending_destructive_ops(self, revision: str = "head") -> list[tuple[str, str]]:
        """Scan migrations pending up to ``revision`` for destructive ops.

        Walks the revisions between the database's current revision and
        ``revision`` and parses each migration module's ``upgrade()`` AST for
        data-destroying calls (``drop_table``, ``drop_column``,
        ``drop_constraint`` on any receiver or import alias) and raw SQL DDL
        in ``execute()`` string literals. Source scanning is dialect-agnostic,
        so it never trips on SQLite's batch table-rebuild SQL the way
        offline-SQL scanning would.

        A revision carrying a non-empty module-level
        ``destructive: str = "<reason>"`` literal is treated as reviewed and
        omitted from the returned list.

        Args:
            revision (str): The target revision (default ``"head"``).

        Returns:
            list[tuple[str, str]]: ``(revision_id, operation)`` pairs (with
            line numbers) for every unapproved destructive call found. Empty
            when the pending range is clean or every drop is approved.
        """
        offences, _ = self._scan_pending_revisions(revision)
        return offences

    async def pending_destructive_ops_async(
        self,
        revision: str = "head",
    ) -> list[tuple[str, str]]:
        """Run :meth:`pending_destructive_ops` in a worker thread.

        Args:
            revision (str): The target revision (default ``"head"``).

        Returns:
            list[tuple[str, str]]: ``(revision_id, operation)`` pairs.
        """
        return await asyncio.to_thread(self.pending_destructive_ops, revision)

    def safe_upgrade(self, revision: str = "head", *, force: bool = False) -> None:
        """Upgrade, but refuse destructive migrations unless approved or forced.

        Runs :meth:`pending_destructive_ops` first. If any pending
        migration would drop a table, column or constraint without a
        module-level ``destructive: str = "<reason>"`` marker, raises
        :class:`DestructiveMigrationError` and does **not** touch the
        database — unless ``force=True``, which logs the offences and
        proceeds. Use this in automated deploy pipelines so an
        accidental ``DROP COLUMN`` can't silently delete production data.

        Args:
            revision (str): The target revision (default ``"head"``).
            force (bool): When ``True``, run even if unapproved destructive
                ops are present (after logging them). Defaults to ``False``.

        Raises:
            DestructiveMigrationError: When unapproved destructive ops are
                pending and ``force`` is ``False``.
            RuntimeError: When called from a running event loop; await
                :meth:`safe_upgrade_async` there instead.
        """
        _refuse_running_loop("safe_upgrade")
        offences, approvals = self._scan_pending_revisions(revision)
        for rev, reason in approvals:
            logger.info("allowing reviewed destructive revision %s: %s", rev, reason)
        if offences:
            if not force:
                raise DestructiveMigrationError(offences)
            logger.warning(
                "forcing destructive migration(s): %s",
                ", ".join(f"{rev}: {op}" for rev, op in offences),
            )
        self.upgrade(revision)

    async def safe_upgrade_async(
        self,
        revision: str = "head",
        *,
        force: bool = False,
    ) -> None:
        """Run :meth:`safe_upgrade` in a worker thread, for async callers.

        Args:
            revision (str): The target revision (default ``"head"``).
            force (bool): Run even if destructive ops are pending.

        Raises:
            DestructiveMigrationError: When destructive ops are pending
                and ``force`` is ``False``.
        """
        await asyncio.to_thread(self.safe_upgrade, revision, force=force)

    def squash(
        self,
        message: str = "squash",
        *,
        force: bool = False,
        backup: bool = True,
    ) -> str:
        """Collapse the whole migration history into one fresh root revision.

        Migration files accumulate without bound as a project evolves —
        every schema tweak adds another file under ``versions/`` that
        Alembic must walk on every ``upgrade``. This routine resets that
        history to a single root revision describing the *current*
        schema, so the tree stops growing while existing databases stay
        usable via :meth:`stamp`.

        The flow is **destructive to the configured database** and is
        meant to run against a development database:

        1. Capture the current head (used to name the backup directory).
        2. ``downgrade base`` — drop every table and clear
           ``alembic_version`` so autogenerate sees an empty schema.
        3. Move (``backup=True``) or delete the old revision files out
           of ``versions/``.
        4. Autogenerate one root revision from ``BaseModel.metadata`` —
           the full schema as a single ``upgrade()``.
        5. ``upgrade head`` to recreate the schema and stamp the new
           revision.

        Existing production databases are **not** touched. After
        deploying the squashed tree, mark them as migrated without
        recreating tables: ``tempest db stamp head``.

        Args:
            message (str): Slug/message for the new root revision.
            force (bool): Must be ``True`` to proceed — step 2 drops
                every table in the configured database, so this guards
                against running against the wrong (e.g. production) URL.
            backup (bool): When ``True`` (default), move the old revision
                files into ``versions/_squashed_<oldhead>/`` (a
                non-recursive subdirectory Alembic ignores) instead of
                deleting them outright.

        Returns:
            str: The revision id of the new root migration.

        Raises:
            RuntimeError: When ``force`` is ``False``, when there are no
                revisions to squash, when the migration graph has
                multiple heads (run a merge revision first), or when called
                from a running event loop (await :meth:`squash_async`).
        """
        _refuse_running_loop("squash")
        if not force:
            raise RuntimeError(
                "squash drops every table in the configured database; pass "
                "force=True to confirm the URL points at a development database."
            )
        script = ScriptDirectory.from_config(self.config)
        heads = list(script.get_heads())
        if not heads:
            raise RuntimeError("no revisions to squash.")
        if len(heads) > 1:
            raise RuntimeError(
                f"multiple heads {heads}; run a merge revision before squashing."
            )
        old_head = heads[0]

        self.downgrade("base")

        versions_dir = Path(script.versions)
        revision_files = [
            path for path in versions_dir.glob("*.py") if path.name != "__init__.py"
        ]
        if backup:
            backup_dir = versions_dir / f"_squashed_{old_head}"
            backup_dir.mkdir(parents=True, exist_ok=True)
            for path in revision_files:
                path.rename(backup_dir / path.name)
        else:
            for path in revision_files:
                path.unlink()

        new_script = self.revision(message=message, autogenerate=True)
        self.upgrade("head")

        new_revision = getattr(new_script, "revision", None)
        if isinstance(new_revision, str):
            return new_revision
        return self.current() or ""

    async def squash_async(
        self,
        message: str = "squash",
        *,
        force: bool = False,
        backup: bool = True,
    ) -> str:
        """Run :meth:`squash` in a worker thread, for async callers.

        Args:
            message (str): Slug/message for the new root revision.
            force (bool): Must be ``True`` to proceed.
            backup (bool): Move the old revision files aside instead of
                deleting them.

        Returns:
            str: The revision id of the new root migration.

        Raises:
            RuntimeError: When ``force`` is ``False``, when there are no
                revisions to squash, or when the graph has multiple heads.
        """
        return await asyncio.to_thread(self.squash, message, force=force, backup=backup)

    def schema_at_head_check(
        self, db: AsyncDatabaseManager
    ) -> Callable[[], Awaitable[bool]]:
        """Build a readiness check: is the database stamped at the head?

        The returned callable fits ``make_health_router(checks=...)``. Each
        call reads the stamp with :meth:`current_async` over ``db.engine``
        (the app's pool, resolved per call so the check can be built
        before the lifespan connects) and the head with :meth:`heads` in a
        worker thread, since that walks the migration files on disk.

        Args:
            db (AsyncDatabaseManager): The app's database manager. It must
                be connected by the time the probe runs.

        Returns:
            Callable[[], Awaitable[bool]]: A check that answers ``True``
            when the migration tree has exactly one head and the database
            is stamped at it, and ``False`` otherwise — including an empty
            tree, an unstamped database, or one behind the head. A
            database with several stamped heads raises ``CommandError``,
            which the health router counts as failed.
        """

        async def _schema_at_head() -> bool:
            revision = await self.current_async(bind=db.engine)
            heads = await asyncio.to_thread(self.heads)
            return heads == [revision]

        return _schema_at_head

    def base_revision(self) -> str:
        """Return the root revision of the migration tree.

        This is the revision to stamp when adopting a schema that already
        exists — never ``head``, which is :meth:`stamp`'s default and the
        wrong answer for adoption.

        Returns:
            str: The single root revision identifier.

        Raises:
            AmbiguousBaseRevisionError: When the tree has no revisions, or
                more than one root.
        """
        bases: list[str] = list(ScriptDirectory.from_config(self.config).get_bases())
        if len(bases) != 1:
            raise AmbiguousBaseRevisionError(bases)
        return bases[0]

    def adopt(self) -> bool:
        """Bring a pre-Alembic database under Alembic, without upgrading.

        Stamps the **base** revision when the database holds application
        tables but no ``alembic_version`` row — the state a project reaches
        by creating its schema with ``create_all`` before it had
        migrations. Stamping the base says "the baseline is already
        applied", which is true, and leaves every revision after it
        pending, which is also true.

        Does nothing when the database is already stamped (there is
        nothing to adopt) or when it is empty (the baseline will create the
        tables itself, so stamping would skip the work).

        Returns:
            bool: ``True`` when a stamp was written.

        Raises:
            AmbiguousBaseRevisionError: When adoption is needed but the
                tree has no single root to stamp.
            RuntimeError: When no source resolves the database URL
                (:data:`MISSING_DATABASE_URL_MESSAGE`), or when
                called from a running event loop (await
                :meth:`adopt_async`).
        """
        _refuse_running_loop("adopt")
        if self.current() is not None:
            return False
        if not self.has_existing_schema():
            return False
        self.stamp(self.base_revision())
        return True

    async def adopt_async(self) -> bool:
        """Run :meth:`adopt` in a worker thread, for async callers.

        Returns:
            bool: ``True`` when a stamp was written.

        Raises:
            AmbiguousBaseRevisionError: When adoption is needed but the
                tree has no single root to stamp.
            RuntimeError: When no source resolves the database URL
                (:data:`MISSING_DATABASE_URL_MESSAGE`).
        """
        return await asyncio.to_thread(self.adopt)

    def sync_schema(self, *, force: bool = False) -> SchemaSyncOutcomeEnum:
        """Bring the schema in line with the migration tree, from any state.

        This is the whole first-boot bootstrap, and it exists because the
        obvious hand-written version is wrong in a way that stays invisible
        for weeks. That version calls ``create_tables()`` and then
        ``stamp("head")``: ``create_all`` is ``CREATE TABLE IF NOT
        EXISTS``, so against a schema that already exists it adds no
        column, and the stamp then records every revision as applied.
        ``alembic current`` answers ``head``, ``alembic upgrade head`` has
        nothing to do, ``alembic history`` looks clean — and the first
        query touching a column a migration was supposed to add fails in
        production, far from the cause.

        The three states this distinguishes:

        * **Empty database** — no stamp and no application table;
          ``upgrade`` runs the whole tree, and the schema the baseline
          builds is by construction the one later revisions expect to
          alter. The destructive guard is skipped here: every revision is
          pending, so a ``drop_column`` anywhere in the project's history
          would otherwise refuse the very first boot, and there is no row
          for it to destroy.
        * **Database that predates Alembic** — :meth:`adopt` stamps the
          base, then ``safe_upgrade`` runs everything after it.
        * **Database already under Alembic** — ``safe_upgrade`` alone.

        From a lifespan hook, await :meth:`sync_schema_async` — this
        method raises when an event loop is already running.

        Args:
            force (bool): Passed to :meth:`safe_upgrade`. Destructive
                migrations are refused without it, except on an empty
                database.

        Returns:
            SchemaSyncOutcomeEnum: Which of the three paths ran.

        Raises:
            DestructiveMigrationError: When a pending migration drops a
                table, column or constraint, the database already holds
                application tables and ``force`` is ``False``.
            AmbiguousBaseRevisionError: When adoption is needed but the
                tree has no single root to stamp.
            RuntimeError: When no source resolves the database URL
                (:data:`MISSING_DATABASE_URL_MESSAGE`), or when
                called from a running event loop (await
                :meth:`sync_schema_async`).
        """
        _refuse_running_loop("sync_schema")
        if not self.heads():
            return SchemaSyncOutcomeEnum.NO_MIGRATIONS
        if self.current() is None and not self.has_existing_schema():
            self.upgrade()
            return SchemaSyncOutcomeEnum.SYNCED
        adopted = self.adopt()
        self.safe_upgrade(force=force)
        return (
            SchemaSyncOutcomeEnum.ADOPTED if adopted else SchemaSyncOutcomeEnum.SYNCED
        )

    async def sync_schema_async(self, *, force: bool = False) -> SchemaSyncOutcomeEnum:
        """Run :meth:`sync_schema` in a worker thread, for async callers.

        The call to make from a FastAPI lifespan: the worker thread has no
        event loop, so the ``asyncio.run`` inside ``env.py`` works there.

        Args:
            force (bool): Passed to :meth:`safe_upgrade`.

        Returns:
            SchemaSyncOutcomeEnum: Which of the three paths ran.

        Raises:
            DestructiveMigrationError: When a pending migration drops a
                table, column or constraint, the database already holds
                application tables and ``force`` is ``False``.
            AmbiguousBaseRevisionError: When adoption is needed but the
                tree has no single root to stamp.
            RuntimeError: When no source resolves the database URL
                (:data:`MISSING_DATABASE_URL_MESSAGE`).
        """
        return await asyncio.to_thread(self.sync_schema, force=force)


__all__: list[str] = [
    "AlembicHelper",
    "AmbiguousBaseRevisionError",
    "DestructiveMigrationError",
    "SchemaSyncOutcomeEnum",
    "require_sqlite_foreign_keys_off",
]
