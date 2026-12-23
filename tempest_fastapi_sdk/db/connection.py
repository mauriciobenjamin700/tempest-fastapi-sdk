"""Async database manager with engine/session lifecycle helpers."""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any
from uuid import uuid4

from sqlalchemy import MetaData, event, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import AsyncAdaptedQueuePool, Pool, PoolResetState

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.utils._url import mask_url_password

_MEMORY_URL_MARKERS: tuple[str, ...] = (":memory:", "mode=memory")
"""Substrings that make a SQLite URL an in-memory database."""


def is_memory_sqlite_url(db_url: str) -> bool:
    """Whether a URL points at an in-memory SQLite database.

    Args:
        db_url (str): The connection URL.

    Returns:
        bool: ``True`` for ``sqlite+aiosqlite:///:memory:`` and for the
        ``mode=memory`` URI form, ``False`` for a file or another backend.
    """
    if make_url(db_url).get_backend_name() != "sqlite":
        return False
    return any(marker in db_url for marker in _MEMORY_URL_MARKERS)


def shared_memory_url(name: str) -> str:
    """Build a shared-cache in-memory SQLite URL.

    Args:
        name (str): Database name, unique per manager so two managers do
            not end up talking to the same in-memory database.

    Returns:
        str: A URL every connection of one engine resolves to the same
        in-memory database, instead of the private one each connection
        gets with plain ``:memory:``.
    """
    return f"sqlite+aiosqlite:///file:{name}?mode=memory&cache=shared&uri=true"


def enable_sqlite_savepoints(engine: AsyncEngine) -> None:
    """Make ``SAVEPOINT`` behave on SQLite the way it does on PostgreSQL.

    The ``pysqlite`` driver that ``aiosqlite`` builds on opens
    transactions implicitly and, by default, never emits a ``BEGIN``.
    SQLite therefore sees the ``SAVEPOINT`` as the outermost transaction,
    and the matching ``RELEASE SAVEPOINT`` **commits** it. The damage is
    invisible on the failure path — a rollback to the savepoint still
    works — and only shows up when a nested block exits *cleanly* and
    the surrounding transaction is later rolled back: the supposedly
    pending rows are already durable.

    That is the difference between the SDK's production backend and its
    test backend silently disagreeing about atomicity, so the manager
    applies SQLAlchemy's documented remedy to every SQLite engine it
    builds: turn off the driver's implicit transaction handling, then
    emit ``BEGIN`` explicitly when SQLAlchemy starts a transaction.

    Idempotent per engine — re-registering the same handlers is
    harmless, and the listeners are attached to ``engine.sync_engine``
    because the driver-level events fire there, not on the async facade.

    Args:
        engine (AsyncEngine): The SQLite engine to configure. Passing a
            non-SQLite engine would break its transaction handling, so
            callers building their own engine must gate on the backend.

    A third listener closes the hole a failed ``COMMIT`` leaves behind.
    When SQLite refuses the ``COMMIT`` (``database is locked``), the
    transaction stays open on the driver connection, but SQLAlchemy has
    already marked its own transaction inactive: closing the
    :class:`~sqlalchemy.engine.Connection` neither rolls back nor lets
    the pool do it (the pool is told the transaction was reset). The
    connection goes back to the pool inside the open transaction, and
    its next user fails on ``BEGIN`` with ``cannot start a transaction
    within a transaction``. The ``reset`` listener rolls back on
    check-in whenever the driver still reports ``in_transaction``.

    Measured with aiosqlite 0.22.1 and SQLite 3.47.1 in the rollback
    journal. A ``COMMIT`` forced to fail (another connection holding a
    read transaction, ``busy_timeout`` of 0.1 s) left the connection
    dirty every time on SQLAlchemy 2.0.52 and 2.1.3 without this
    listener, and clean with it. Two read-modify-write transactions
    racing on one file, on 2.0.52, had the first ``COMMIT`` refused in
    8 to 11 of 200 trials per run, with ``busy_timeout`` unset, 0.1 s or
    30 s alike, and every refusal left a dirty connection; with the
    listener, 6 of 200 refused and none dirty. In WAL mode a reader
    does not block ``COMMIT``, and the same race refused 0 of 200.

    Args:
        engine (AsyncEngine): The SQLite engine to configure. Passing a
            non-SQLite engine would break its transaction handling, so
            callers building their own engine must gate on the backend.

    Notes:
        ``tests/db/test_transaction.py`` pins the RELEASE path, which is
        the one that regressed silently before this existed.
        ``tests/db/test_sqlite_failed_commit.py`` pins the failed
        ``COMMIT`` path.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _disable_implicit_begin(dbapi_connection: Any, _record: Any) -> None:
        """Stop the driver from managing transactions on its own."""
        dbapi_connection.isolation_level = None

    @event.listens_for(engine.sync_engine, "begin")
    def _emit_explicit_begin(connection: Connection) -> None:
        """Open a real transaction so SAVEPOINT nests inside one."""
        connection.exec_driver_sql("BEGIN")

    @event.listens_for(engine.sync_engine, "reset")
    def _rollback_orphaned_transaction(
        dbapi_connection: Any,
        _record: Any,
        reset_state: PoolResetState,
    ) -> None:
        """Roll back a driver transaction SQLAlchemy no longer tracks.

        Only acts when the pool was told the transaction was already
        reset — otherwise the pool's own rollback follows this listener —
        and only when the reset may await, since the rollback is a round
        trip to the aiosqlite thread.

        Args:
            dbapi_connection (Any): The pooled, adapted driver connection.
            _record (Any): The pool's connection record (unused).
            reset_state (PoolResetState): Why and how the pool resets.
        """
        if not reset_state.transaction_was_reset:
            return
        if reset_state.terminate_only or not reset_state.asyncio_safe:
            return
        if dbapi_connection.driver_connection.in_transaction:
            dbapi_connection.rollback()


def enable_sqlite_wal(engine: AsyncEngine) -> None:
    """Put every connection of a SQLite engine in WAL mode.

    In the default rollback journal a reader and a writer exclude each
    other, so the moment an application grows a worker — web process and
    ``taskiq worker`` on one ``app.db`` — the second one fails. Measured
    across two processes, one holding a read transaction open while the
    other inserts:

    ==================  ==========================================
    ``journal_mode``    Result for the writer
    ==================  ==========================================
    ``delete``          waits the whole ``busy_timeout``, then
                        ``sqlite3.OperationalError: database is
                        locked``
    ``wal``             commits immediately
    ==================  ==========================================

    WAL is a property of the **database file**, not of the connection:
    setting it once is enough, it survives the process, and every later
    connection from any process opens the file already in WAL. Emitting
    the pragma per connection is therefore idempotent, and it is done
    per connection only so the very first connection of a brand-new file
    switches it too. On an in-memory database the pragma is a no-op —
    SQLite answers ``memory`` and keeps its own journal, without error.

    Args:
        engine (AsyncEngine): The SQLite engine to configure. Emitting
            this pragma against another backend would fail, so callers
            building their own engine must gate on the backend.

    Notes:
        WAL admits one writer at a time; the others queue (see
        ``sqlite_busy_timeout``). What no amount of waiting fixes is a
        transaction that **reads first and writes later** — promoting
        the lock fails at once when another connection wrote in
        between, and ``busy_timeout`` does not apply because there is
        nothing to wait for. Claim the row, do the long work with no
        session open, then persist.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _set_wal(dbapi_connection: Any, _record: Any) -> None:
        """Switch the file this connection just opened into WAL."""
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()


def enable_sqlite_foreign_keys(engine: AsyncEngine) -> None:
    """Make SQLite enforce ``FOREIGN KEY`` constraints on every connection.

    SQLite parses ``REFERENCES`` clauses but only checks them on a
    connection that ran ``PRAGMA foreign_keys=ON`` — off is the
    compiled-in default, and the setting lives on the connection, not
    on the database file. Left off, three things pass on SQLite that
    PostgreSQL rejects or does differently. Measured on SQLAlchemy
    2.0.52 and 2.1.3 with aiosqlite 0.22.1, SQLite 3.47.1:

    ========================================  ===========  ==============
    Operation                                 FK off       FK on
    ========================================  ===========  ==============
    insert a child pointing at no parent      accepted     IntegrityError
    delete a parent, ``ON DELETE CASCADE``    child stays  child deleted
    ``add_all([child, parent])`` with no      accepted     IntegrityError
    ``relationship()`` ordering the flush
    ========================================  ===========  ==============

    The pragma is emitted from a ``connect`` listener on
    ``engine.sync_engine``, through the raw driver cursor, so it runs
    once per new connection and **before** any transaction opens.
    SQLite ignores ``PRAGMA foreign_keys`` inside a transaction:
    emitted after :func:`enable_sqlite_savepoints` has issued ``BEGIN``
    it is a silent no-op and the pragma keeps answering ``0``.

    Args:
        engine (AsyncEngine): The SQLite engine to configure. Emitting
            this pragma against another backend would fail, so callers
            building their own engine must gate on the backend.

    Notes:
        Do not run Alembic batch migrations on a connection with this
        on. Batch mode rebuilds a table by creating a copy and dropping
        the original, and with enforcement on the ``DROP TABLE`` runs
        the foreign-key actions: measured with Alembic 1.19.1,
        ``batch_alter_table("org", recreate="always")`` on a parent
        with ``ON DELETE CASCADE`` children deleted every child row
        without raising. :func:`require_sqlite_foreign_keys_off` is the
        check the generated ``env.py`` runs before migrating.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
        """Turn enforcement on before the connection opens a transaction."""
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def _unicode_lower(value: object) -> object:
    """Lowercase a SQLite text value with Python's full Unicode table.

    Args:
        value (object): The SQL argument — ``str`` for text, anything
            else (``NULL``, a number, a blob) for other storage classes.

    Returns:
        object: ``value.lower()`` for a ``str``, the value unchanged
        otherwise, so ``lower(NULL)`` stays ``NULL`` as in SQLite's own.
    """
    return value.lower() if isinstance(value, str) else value


def _unicode_upper(value: object) -> object:
    """Uppercase a SQLite text value with Python's full Unicode table.

    Args:
        value (object): The SQL argument — ``str`` for text, anything
            else (``NULL``, a number, a blob) for other storage classes.

    Returns:
        object: ``value.upper()`` for a ``str``, the value unchanged
        otherwise.
    """
    return value.upper() if isinstance(value, str) else value


def enable_sqlite_unicode_case(engine: AsyncEngine) -> None:
    """Replace SQLite's ASCII-only ``lower`` / ``upper`` with Unicode ones.

    SQLite's built-in ``lower()`` and ``upper()`` fold only ``A``-``Z``
    unless the library was compiled with ICU, and SQLAlchemy compiles
    ``ilike`` on SQLite to ``lower(col) LIKE lower(?)``. So every
    case-insensitive filter — ``icontains``, ``ilike``, ``iexact``,
    ``contains``, ``startswith``, ``endswith`` and the ``{"name": ...}``
    shortcut — ignored accents on the dev/test backend while PostgreSQL
    folded them (#945). Measured on SQLite 3.47.1 against
    ``postgres:17-alpine``, rows ``Café`` / ``CAFÉ`` / ``Ação``:

    ===============================  ==================  ==================
    Filter                           SQLite, built-in    PostgreSQL
    ===============================  ==================  ==================
    ``{"name__icontains": "CAFÉ"}``  ``['CAFÉ']``        ``['CAFÉ', 'Café']``
    ``{"name": "AÇÃO"}``             ``[]``              ``['Ação']``
    ``{"name__iexact": "CAFÉ"}``     ``['CAFÉ']``        ``['CAFÉ', 'Café']``
    ===============================  ==================  ==================

    With this listener SQLite answers the PostgreSQL column for each.
    Both functions are registered per connection, from a ``connect``
    listener, with ``deterministic=True`` so SQLite may still use them
    in an index expression or a partial-index ``WHERE``.

    Scope: plain ``LIKE`` (the ``like`` operator) does not call
    ``lower`` and keeps SQLite's own ASCII-only case folding. And the
    folding is Python's ``str.lower`` / ``str.upper``, which differ from
    PostgreSQL's locale-driven ones on special cases —
    ``upper('straße')`` is ``'STRASSE'`` here and ``'STRAẞE'`` on
    ``postgres:17-alpine``.

    Args:
        engine (AsyncEngine): The SQLite engine to configure. Calling
            ``create_function`` on another backend's driver connection
            would fail, so callers building their own engine must gate on
            the backend.
    """

    @event.listens_for(engine.sync_engine, "connect")
    def _register_unicode_case(dbapi_connection: Any, _record: Any) -> None:
        """Register the Unicode ``lower`` / ``upper`` on this connection."""
        dbapi_connection.create_function("lower", 1, _unicode_lower, deterministic=True)
        dbapi_connection.create_function("upper", 1, _unicode_upper, deterministic=True)


def _configure_sqlite_engine(
    engine: AsyncEngine,
    *,
    wal: bool,
    foreign_keys: bool,
) -> None:
    """Apply the SDK's SQLite behaviour to an engine it just built.

    The single place that decides what a SQLite engine built by the SDK
    looks like, so :class:`AsyncDatabaseManager` and
    :func:`tempest_fastapi_sdk.testing.create_test_engine` cannot drift
    apart again — before this existed the test engine applied neither
    savepoints nor foreign keys while the manager applied savepoints.
    Savepoints and Unicode ``lower`` / ``upper``
    (:func:`enable_sqlite_unicode_case`) are always applied; WAL and
    foreign keys are the knobs.

    Args:
        engine (AsyncEngine): A freshly created SQLite engine.
        wal (bool): Whether to apply :func:`enable_sqlite_wal`.
        foreign_keys (bool): Whether to apply
            :func:`enable_sqlite_foreign_keys`.
    """
    if foreign_keys:
        enable_sqlite_foreign_keys(engine)
    enable_sqlite_savepoints(engine)
    enable_sqlite_unicode_case(engine)
    if wal:
        enable_sqlite_wal(engine)


class AsyncDatabaseManager(LifespanDependencyMixin["AsyncDatabaseManager"]):
    """Manage the async SQLAlchemy engine and session lifecycle.

    Handles engine creation tailored to the database backend (SQLite
    gets ``check_same_thread=False`` by default, everything else
    gets a pooled config), session factory construction, and table
    create/drop helpers. Designed to be instantiated once per
    application and reused across requests.

    Backend detection uses ``sqlalchemy.engine.make_url`` so URLs
    like ``sqlite+aiosqlite://...`` are matched precisely without
    relying on substring tricks.

    SQLite engines are additionally put in WAL mode with a 30-second
    busy timeout, which is what makes "web process plus worker on the
    same file" work at all — see :func:`enable_sqlite_wal` for the
    measurement and for the one contention WAL does **not** fix. They
    also enforce foreign keys (:func:`enable_sqlite_foreign_keys`), so
    an orphan row or a missing ``ON DELETE CASCADE`` fails the way it
    does on PostgreSQL, and register Unicode ``lower`` / ``upper``
    (:func:`enable_sqlite_unicode_case`), so ``icontains`` / ``iexact``
    fold accents the way PostgreSQL does.

    Attributes:
        is_sqlite (bool): Whether the URL targets a SQLite backend.

    The connection URL itself is stored on a private attribute so it
    never leaks through ``repr()`` or accidental logging. Use the
    :attr:`db_url_safe` property when a redacted form is needed.
    """

    def __init__(
        self,
        db_url: str,
        *,
        echo: bool = False,
        pool_size: int = 10,
        max_overflow: int = 20,
        pool_recycle: int = 3600,
        connect_args: dict[str, Any] | None = None,
        poolclass: type[Pool] | None = None,
        sqlite_wal: bool = True,
        sqlite_busy_timeout: float = 30.0,
        sqlite_foreign_keys: bool = True,
        **engine_kwargs: Any,
    ) -> None:
        """Initialize the manager (does not open connections yet).

        Args:
            db_url (str): The database connection URL.
            echo (bool): Whether to emit SQL to stdout.
            pool_size (int): Number of permanent connections in the
                pool. Ignored for SQLite URLs.
            max_overflow (int): Extra connections allowed above the
                pool size. Ignored for SQLite URLs.
            pool_recycle (int): Recycle connections older than this
                many seconds. Ignored for SQLite URLs.
            connect_args (dict[str, Any] | None): Driver-level
                arguments forwarded to ``create_async_engine``
                (e.g. ``{"ssl": "require"}`` for asyncpg). SQLite
                always receives ``check_same_thread=False`` unless
                explicitly overridden here.
            poolclass (type[Pool] | None): Override SQLAlchemy's
                default pool class. Useful for tests
                (``poolclass=NullPool``) or specialized topologies.
            sqlite_wal (bool): Whether SQLite engines are put in WAL
                mode (see :func:`enable_sqlite_wal`). Ignored on every
                other backend. Turn it off only for a file on a
                filesystem without working shared memory — WAL needs
                ``mmap``, so some network mounts reject it.
            sqlite_busy_timeout (float): Seconds a SQLite connection
                waits for a lock held by another connection before
                giving up with ``database is locked``. Forwarded to the
                driver as ``connect_args["timeout"]``; the driver's own
                default is 5 seconds, which is short for a worker that
                writes in bursts. Ignored on every other backend, and
                ignored here when ``connect_args`` already carries a
                ``timeout``.
            sqlite_foreign_keys (bool): Whether SQLite engines enforce
                ``FOREIGN KEY`` constraints and their ``ON DELETE``
                actions (see :func:`enable_sqlite_foreign_keys`).
                Ignored on every other backend. Turn it off only for a
                database that already holds orphan rows you cannot
                clean up yet.
            **engine_kwargs: Any additional keyword arguments are
                passed through to ``create_async_engine`` verbatim.
        """
        self._db_url: str = db_url
        self.is_sqlite: bool = make_url(db_url).get_backend_name() == "sqlite"
        self.is_memory_sqlite: bool = is_memory_sqlite_url(db_url)
        self._memory_keepalive: AsyncConnection | None = None
        self._sqlite_wal: bool = sqlite_wal
        self._sqlite_busy_timeout: float = sqlite_busy_timeout
        self._sqlite_foreign_keys: bool = sqlite_foreign_keys
        self._echo: bool = echo
        self._pool_size: int = pool_size
        self._max_overflow: int = max_overflow
        self._pool_recycle: int = pool_recycle
        self._connect_args: dict[str, Any] = dict(connect_args or {})
        self._poolclass: type[Pool] | None = poolclass
        self._engine_kwargs: dict[str, Any] = engine_kwargs
        self._engine: AsyncEngine | None = None
        self._session_maker: async_sessionmaker[AsyncSession] | None = None
        self._owns_engine: bool = True

    @classmethod
    def from_engine(
        cls,
        engine: AsyncEngine,
        *,
        session_maker: async_sessionmaker[AsyncSession] | None = None,
    ) -> "AsyncDatabaseManager":
        """Adopt an engine the service already built, instead of a URL.

        The manager is connected from the start and uses ``engine`` as is:
        :meth:`connect` creates nothing, the SQLite tuning of the URL
        constructor (WAL, busy timeout, foreign keys, Unicode case) is not
        applied, and :meth:`disconnect` leaves the engine open, because its
        owner disposes of it. Sessions share the engine's pool, so an
        in-memory SQLite database the service already holds is the one the
        manager sees.

        Args:
            engine (AsyncEngine): The service's engine.
            session_maker (async_sessionmaker[AsyncSession] | None): The
                service's session factory, used by :meth:`transaction` and
                the other session helpers; ``None`` builds one on ``engine``
                with ``expire_on_commit=False``.

        Returns:
            AsyncDatabaseManager: A connected manager over ``engine``.
        """
        manager = cls(engine.url.render_as_string(hide_password=False))
        manager._engine = engine
        manager._session_maker = session_maker or async_sessionmaker(
            engine, expire_on_commit=False, class_=AsyncSession
        )
        manager._owns_engine = False
        return manager

    @classmethod
    def from_session_maker(
        cls, session_maker: async_sessionmaker[AsyncSession]
    ) -> "AsyncDatabaseManager":
        """Adopt the service's ``async_sessionmaker`` and the engine it binds.

        Same as :meth:`from_engine` with the engine read from the factory's
        ``bind``.

        Args:
            session_maker (async_sessionmaker[AsyncSession]): A factory built
                with ``async_sessionmaker(engine, ...)``.

        Returns:
            AsyncDatabaseManager: A connected manager over that engine.

        Raises:
            ValueError: When the factory is not bound to an ``AsyncEngine``.
        """
        bind = session_maker.kw.get("bind")
        if not isinstance(bind, AsyncEngine):
            raise ValueError(
                "session_maker must be bound to an AsyncEngine "
                "(async_sessionmaker(engine, ...))"
            )
        return cls.from_engine(bind, session_maker=session_maker)

    @property
    def db_url_safe(self) -> str:
        """Return the URL with the password masked.

        Useful for diagnostics, health payloads or log lines —
        ``postgresql+asyncpg://user:pass@host:5432/db`` becomes
        ``postgresql+asyncpg://user:***@host:5432/db``. Only the password
        is replaced (SQLAlchemy's ``render_as_string(hide_password=True)``):
        the username, host, port, database and query string are kept, so
        treat the result as internal-facing if the username is itself
        sensitive. A URL without a password (SQLite) comes back unchanged.

        Returns:
            str: The URL safe to surface outside the manager.
        """
        return mask_url_password(self._db_url)

    @property
    def engine(self) -> AsyncEngine:
        """Return the live async engine.

        Useful for instrumentation that attaches to the engine
        directly — e.g.
        :class:`~tempest_fastapi_sdk.db.slow_query.SlowQueryLogger`
        or OpenTelemetry's SQLAlchemy instrumentor.

        Returns:
            AsyncEngine: The initialized engine.

        Raises:
            RuntimeError: If :meth:`connect` has not run yet.
        """
        if self._engine is None:
            raise RuntimeError(
                "AsyncDatabaseManager is not connected. "
                "Call await manager.connect() before accessing the engine."
            )
        return self._engine

    @property
    def is_connected(self) -> bool:
        """Whether the engine is currently initialized.

        Returns:
            bool: ``True`` if :meth:`connect` has been called and
            :meth:`disconnect` has not.
        """
        return self._engine is not None

    async def connect(self) -> None:
        """Create the engine and session factory if they don't exist.

        Idempotent — calling twice is a no-op.
        """
        if self._engine is not None:
            return

        kwargs: dict[str, Any] = {"echo": self._echo, **self._engine_kwargs}
        connect_args = dict(self._connect_args)

        if self.is_sqlite:
            connect_args.setdefault("check_same_thread", False)
            connect_args.setdefault("timeout", self._sqlite_busy_timeout)
        else:
            kwargs.setdefault("pool_pre_ping", True)
            kwargs.setdefault("pool_recycle", self._pool_recycle)
            kwargs.setdefault("pool_size", self._pool_size)
            kwargs.setdefault("max_overflow", self._max_overflow)

        if connect_args:
            kwargs["connect_args"] = connect_args
        if self._poolclass is not None:
            kwargs["poolclass"] = self._poolclass

        url = self._db_url
        share_memory = self.is_memory_sqlite and self._poolclass is None
        if share_memory:
            url = shared_memory_url(f"tempest_mem_{uuid4().hex}")
            kwargs["poolclass"] = AsyncAdaptedQueuePool

        self._engine = create_async_engine(url, **kwargs)
        if self.is_sqlite:
            _configure_sqlite_engine(
                self._engine,
                wal=self._sqlite_wal,
                foreign_keys=self._sqlite_foreign_keys,
            )
        if share_memory:
            self._memory_keepalive = await self._engine.connect()
        self._session_maker = async_sessionmaker(
            self._engine,
            expire_on_commit=False,
            class_=AsyncSession,
        )

    async def disconnect(self) -> None:
        """Dispose the engine and clear the session factory.

        Safe to call multiple times. A manager built by :meth:`from_engine`
        or :meth:`from_session_maker` does nothing here: the engine belongs
        to the service, which disposes of it.
        """
        if not self._owns_engine:
            return
        if self._memory_keepalive is not None:
            await self._memory_keepalive.close()
            self._memory_keepalive = None
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
            self._session_maker = None

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator["AsyncDatabaseManager"]:
        """Connect on entry, disconnect on exit, yielding this manager.

        In a FastAPI app, prefer :attr:`lifespan_dependency`, which runs
        this context manager once per application lifespan::

            app = FastAPI(dependencies=[db.lifespan_dependency])

        Per-request sessions still come from :meth:`session_dependency`.

        Yields:
            AsyncDatabaseManager: This connected manager.
        """
        await self.connect()
        try:
            yield self
        finally:
            await self.disconnect()

    def _require_session_maker(self) -> async_sessionmaker[AsyncSession]:
        """Return the session maker, raising if uninitialized.

        Returns:
            async_sessionmaker[AsyncSession]: The configured factory.

        Raises:
            RuntimeError: If :meth:`connect` has not run yet.
        """
        if self._session_maker is None:
            raise RuntimeError(
                "AsyncDatabaseManager is not connected. "
                "Call await manager.connect() before using sessions."
            )
        return self._session_maker

    async def get_session(self) -> AsyncSession:
        """Return a new ``AsyncSession`` bound to the engine.

        Lazy-connects on first use. The caller is responsible for
        closing the session (use :meth:`get_session_context` for
        managed lifecycle).

        Returns:
            AsyncSession: A new session.
        """
        if self._engine is None:
            await self.connect()
        return self._require_session_maker()()

    @asynccontextmanager
    async def get_session_context(self) -> AsyncGenerator[AsyncSession]:
        """Yield a session that **commits on exit** and rolls back on error.

        This is a unit of work, not a plain session scope: a clean exit
        from the ``async with`` block runs ``session.commit()``, an
        exception runs ``session.rollback()`` and re-raises, and the
        session is closed either way. :meth:`transaction` is the same
        context manager under a name that says so.

        Use it where the block **is** the unit of work: scripts, TaskIQ
        tasks, FastStream consumers, agent tools. Do **not** wrap it in a
        FastAPI dependency. The exit code of a ``yield`` dependency runs
        after the response has been sent — measured on FastAPI 0.141.1,
        the ASGI ``http.response.start`` and ``http.response.body``
        messages go out before the ``COMMIT`` — so the client can act on
        a ``204`` before the write is durable, and a commit that fails
        there cannot change the status code the client already received.
        For a request-scoped session use :meth:`session_dependency` (or
        :func:`session_dependency_for` when the manager is built lazily)
        and commit in the service or repository layer.

        Yields:
            AsyncSession: A managed session.

        Raises:
            Exception: Re-raises whatever the caller raised inside
                the ``async with`` block, after rolling back.
        """
        if self._engine is None:
            await self.connect()
        session = self._require_session_maker()()
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    def transaction(self) -> AbstractAsyncContextManager[AsyncSession]:
        """Open a session that **commits on exit** and rolls back on error.

        Explicit-name alias of :meth:`get_session_context`, with the same
        behaviour and the same caveat: never wrap it in a FastAPI
        dependency, because the commit would run after the response is
        sent.

        Not to be confused with
        :func:`tempest_fastapi_sdk.db.transaction.transaction`, which
        takes a session that already exists and groups several
        repository writes into one ``COMMIT``. This method opens a new
        session; the function scopes writes on one you already hold.

        Returns:
            AbstractAsyncContextManager[AsyncSession]: The same context
            manager :meth:`get_session_context` returns.
        """
        return self.get_session_context()

    async def session_dependency(self) -> AsyncGenerator[AsyncSession]:
        """FastAPI dependency yielding one session per request.

        Use as ``Depends(db.session_dependency)``. Differs from
        :meth:`get_session_context` in that it does **not** commit on
        success — commits are the responsibility of the service /
        repository layer. The session is closed when the request
        scope ends; failures bubble up unchanged.

        Binding ``db.session_dependency`` requires the manager to exist
        when the module is imported. When it is built on demand (an
        ``@lru_cache`` factory that reads settings after a boot guard),
        use :func:`session_dependency_for` instead.

        Yields:
            AsyncSession: A request-scoped session.
        """
        session = await self.get_session()
        try:
            yield session
        finally:
            await session.close()

    async def health_check(self) -> bool:
        """Return whether a trivial ``SELECT 1`` succeeds.

        Suitable for ``/health`` endpoints. Swallows every exception
        and returns ``False`` so callers can branch on the result
        without dealing with driver-specific error types.

        Returns:
            bool: ``True`` when the database responded with ``1``,
            ``False`` on any failure.
        """
        try:
            if self._engine is None:
                await self.connect()
            async with self._require_session_maker()() as session:
                result = await session.execute(text("SELECT 1"))
                return result.scalar() == 1
        except Exception:
            return False

    async def create_tables(self, metadata: MetaData | None = None) -> None:
        """Issue ``CREATE TABLE`` for every table registered on ``metadata``.

        Without an argument only the models that inherit the SDK's
        :class:`~tempest_fastapi_sdk.db.model.BaseModel` are created. A
        service that declares its own ``DeclarativeBase`` passes that
        base's ``metadata``; otherwise nothing of its schema is created
        and the first query fails with a missing table.

        Connects lazily when :meth:`connect` has not run yet. Intended
        for tests and local development. Production schemas should be
        managed by Alembic (see
        :class:`tempest_fastapi_sdk.db.migrations.AlembicHelper`).

        Args:
            metadata (MetaData | None): The metadata whose tables are
                created. Defaults to ``BaseModel.metadata``.
        """
        if self._engine is None:
            await self.connect()
        target = BaseModel.metadata if metadata is None else metadata
        async with self.engine.begin() as conn:
            await conn.run_sync(target.create_all)

    async def drop_tables(self, metadata: MetaData | None = None) -> None:
        """Issue ``DROP TABLE`` for every table registered on ``metadata``.

        Without an argument only the tables of the SDK's
        :class:`~tempest_fastapi_sdk.db.model.BaseModel` are dropped;
        pass the ``metadata`` of your own ``DeclarativeBase`` to drop its
        tables. Connects lazily when :meth:`connect` has not run yet.
        Intended for tests and local development.

        Args:
            metadata (MetaData | None): The metadata whose tables are
                dropped. Defaults to ``BaseModel.metadata``.
        """
        if self._engine is None:
            await self.connect()
        target = BaseModel.metadata if metadata is None else metadata
        async with self.engine.begin() as conn:
            await conn.run_sync(target.drop_all)


def session_dependency_for(
    get_db: Callable[[], AsyncDatabaseManager],
) -> Callable[[], AsyncGenerator[AsyncSession]]:
    """Build a request-session dependency for a manager built on demand.

    ``Depends(db.session_dependency)`` needs ``db`` at import time. A
    service that builds the manager lazily — an ``@lru_cache`` factory
    that reads settings only after a boot guard, and that tests swap for
    a test database — passes the factory here instead. ``get_db`` is
    called once per request, never at import.

    The returned dependency has the semantics of
    :meth:`AsyncDatabaseManager.session_dependency`: one session per
    request, **no** commit on success, the session closed when the
    request scope ends — also when the endpoint raises. It opens the
    session itself instead of iterating the manager's generator, so there
    is no inner generator left suspended for the garbage collector when
    FastAPI throws into the dependency.

    Build it once, at module level (``get_session =
    session_dependency_for(get_db)``). FastAPI caches a dependency per
    request by callable identity, so two separate calls produce two
    functions and, used in one request, two sessions.

    Args:
        get_db (Callable[[], AsyncDatabaseManager]): Zero-argument
            factory returning the manager, typically ``@lru_cache``-d.

    Returns:
        Callable[[], AsyncGenerator[AsyncSession]]: The dependency, for
        ``Depends(...)``.
    """

    async def dependency() -> AsyncGenerator[AsyncSession]:
        """Yield one uncommitted request session from ``get_db()``.

        Yields:
            AsyncSession: A request-scoped session.
        """
        session = await get_db().get_session()
        try:
            yield session
        finally:
            await session.close()

    return dependency


__all__: list[str] = [
    "AsyncDatabaseManager",
    "enable_sqlite_foreign_keys",
    "enable_sqlite_savepoints",
    "enable_sqlite_unicode_case",
    "enable_sqlite_wal",
    "is_memory_sqlite_url",
    "session_dependency_for",
    "shared_memory_url",
]
