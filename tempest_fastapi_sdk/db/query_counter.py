"""Count SQL statements and their time per request or task.

:class:`~tempest_fastapi_sdk.db.slow_query.SlowQueryLogger` logs the single
statement that crossed a time threshold, so an N+1 — many fast queries
issued by one request — never shows up in it. :class:`QueryCounter` is the
other half: it attaches ``before_cursor_execute`` / ``after_cursor_execute``
listeners to an engine and adds every statement to the accumulator bound to
the current context, so the request (or task) that issued 37 queries says so.

Design notes:

* **The scope is a context variable, not the engine.** :func:`track_queries`
  binds a fresh accumulator for the current context — one request, one task
  — and :func:`current_query_stats` reads it from any layer. Concurrent
  requests and concurrent tasks each see only their own statements, the same
  isolation :data:`~tempest_fastapi_sdk.core.timing.layer_timings_ctx` gives
  per-layer timings.
* **The accumulator is mutated, never re-set.** ``AsyncEngine`` runs the
  listeners inside a greenlet that shares the calling task's context, and an
  ``asyncio`` child task copies the context of its parent. Mutating the bound
  object (instead of calling ``ContextVar.set`` from the listener) is what
  makes a statement issued from either one land in the scope that was open
  when it started.
* **Nested scopes count upwards.** A statement is added to the innermost
  scope and to every scope that encloses it, so a middleware reading the
  request total still sees the queries of an inner
  ``with track_queries():`` block.
* **Outside a scope nothing is counted.** A statement issued with no scope
  bound (boot, a script) costs one context-variable lookup and is dropped,
  and :func:`current_query_stats` answers zeros there.
* **Which query repeats is opt-in.** ``warn_repeated`` reads the stack on
  every statement to tell the line of the project that issued it, so it is
  off by default and the counter alone never pays for it.
* **Async engines too.** ``AsyncEngine`` is unwrapped to its
  ``.sync_engine``, like :class:`SlowQueryLogger` does.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import event

from tempest_fastapi_sdk.db.query_recorder import (
    RepeatedQuery,
    is_transaction_control,
    normalize_statement,
    query_origin,
)
from tempest_fastapi_sdk.db.slow_query import _to_sync_engine

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger("tempest_fastapi_sdk.db.query_counter")

_START_KEY: Final[str] = "_tempest_query_counter_start"
"""Key under which a statement's start time is stashed on ``conn.info``.

Distinct from the key :class:`SlowQueryLogger` uses, so both can be
attached to the same engine without clobbering each other.
"""

_REPEAT_KEY: Final[str] = "_tempest_query_counter_repeat"
"""Key under which the identity of a statement is stashed on ``conn.info``."""

_QueryKey = tuple[str, tuple[str, ...]]
"""Normalized SQL and the lines it came from."""


@dataclass(frozen=True, slots=True)
class QueryStats:
    """Snapshot of the statements counted in the current scope.

    Attributes:
        count (int): Statements issued (one per ``cursor.execute`` /
            ``executemany``), including those that raised.
        total_ms (float): Sum of the wall-clock time each completed
            statement spent between ``before_cursor_execute`` and
            ``after_cursor_execute``, in milliseconds. Fetching rows after
            the cursor returned is not included.
    """

    count: int = 0
    total_ms: float = 0.0


class _QueryAccumulator:
    """Mutable per-scope counter bound by :func:`track_queries`.

    Attributes:
        count (int): Statements counted so far.
        total_ms (float): Accumulated statement time in milliseconds.
        parent (_QueryAccumulator | None): The enclosing scope, which also
            receives every statement counted here.
        repeats (dict[_QueryKey, list[float]]): Count and milliseconds of each
            query. Filled only by a counter with ``warn_repeated``.
        min_repeats (int): The ``warn_repeated`` of that counter.
    """

    __slots__ = ("count", "min_repeats", "parent", "repeats", "total_ms")

    def __init__(self, parent: _QueryAccumulator | None) -> None:
        """Initialize an empty accumulator.

        Args:
            parent (_QueryAccumulator | None): The enclosing scope, or
                ``None`` for the outermost one.
        """
        self.count: int = 0
        self.total_ms: float = 0.0
        self.parent: _QueryAccumulator | None = parent
        self.repeats: dict[_QueryKey, list[float]] = {}
        self.min_repeats: int = 0


_query_scope_ctx: ContextVar[_QueryAccumulator | None] = ContextVar(
    "tempest_query_scope",
    default=None,
)


_attached_counters: list[int] = [0]
"""How many :class:`QueryCounter` instances are attached right now, process-wide.

A one-element list so :meth:`QueryCounter.attach` / :meth:`QueryCounter.detach`
mutate it without a ``global`` statement. Read through
:func:`_any_counter_attached`.
"""


def _any_counter_attached() -> bool:
    """Return whether at least one :class:`QueryCounter` is attached.

    ``SlowRequestMiddleware`` uses it to tell "this request issued zero
    queries" apart from "nothing is counting queries in this process", which
    :func:`current_query_stats` cannot: both answer zeros.

    Returns:
        bool: ``True`` while any counter sits between :meth:`QueryCounter.attach`
        and :meth:`QueryCounter.detach`.
    """
    return _attached_counters[0] > 0


@contextmanager
def track_queries() -> Iterator[None]:
    """Bind a fresh query accumulator for the duration of the block.

    Use it around a background task, a CLI command or any unit of work that
    is not an HTTP request (``AccessLogMiddleware(include_query_count=True)``
    binds one per request). Inside the block,
    :func:`current_query_stats` returns the statements issued since it was
    entered; on exit the previous scope is restored. Nested blocks count
    upwards: the enclosing scope also sees the inner block's statements.

    Works in sync and async code alike — it is a plain context manager over
    a :class:`~contextvars.ContextVar`, so each ``asyncio`` task that enters
    it gets its own scope.

    Example:
        >>> with track_queries():
        ...     await repository.list()
        ...     stats = current_query_stats()

    Yields:
        None: The block runs with the new scope bound.
    """
    token = _query_scope_ctx.set(_QueryAccumulator(_query_scope_ctx.get()))
    try:
        yield
    finally:
        _query_scope_ctx.reset(token)


def current_query_stats() -> QueryStats:
    """Return the statements counted in the current scope so far.

    Readable from any layer — router, service, repository, a task — while a
    :func:`track_queries` block (or ``AccessLogMiddleware`` with
    ``include_query_count=True``) is active and a :class:`QueryCounter` is
    attached to the engine.

    Returns:
        QueryStats: Count and total time of the statements issued in the
        innermost active scope, or ``QueryStats(count=0, total_ms=0.0)``
        when no scope is bound.
    """
    current = _query_scope_ctx.get()
    if current is None:
        return QueryStats()
    return QueryStats(count=current.count, total_ms=current.total_ms)


def current_repeated_queries() -> list[RepeatedQuery]:
    """Return the queries that repeated in the current scope so far.

    Needs a :class:`QueryCounter` with ``warn_repeated``; the queries returned
    are the ones that reached it.

    Returns:
        list[RepeatedQuery]: The most repeated first. Empty when nothing
        repeated, when no scope is bound, or without ``warn_repeated``.
    """
    current = _query_scope_ctx.get()
    if current is None or not current.min_repeats:
        return []
    return sorted(
        (
            RepeatedQuery(statement, int(count), total_ms, origin)
            for (statement, origin), (count, total_ms) in current.repeats.items()
            if count >= current.min_repeats
        ),
        key=lambda query: query.count,
        reverse=True,
    )


class QueryCounter:
    """Count statements and their time into the active :func:`track_queries` scope.

    Attach once per engine at application boot. Attaching two counters to
    the same engine counts every statement twice.

    Example:
        >>> from tempest_fastapi_sdk.db import AsyncDatabaseManager, QueryCounter
        >>> db = AsyncDatabaseManager("sqlite+aiosqlite://")
        >>> await db.connect()
        >>> QueryCounter(db.engine, warn_above=50).attach()

    Attributes:
        warn_above (int | None): When set, the statement that takes a scope
            past this many queries is logged once at ``level``.
        warn_repeated (int | None): When set, a query that runs this many times
            from the same lines in one scope is logged once at ``level``.
        level (int): Logging level of that warning.
    """

    def __init__(
        self,
        engine: Engine | AsyncEngine,
        *,
        warn_above: int | None = None,
        warn_repeated: int | None = None,
        level: int = logging.WARNING,
    ) -> None:
        """Initialize the counter (does not attach listeners yet).

        Args:
            engine (Engine | AsyncEngine): The engine to instrument.
                ``AsyncEngine`` is unwrapped to its ``.sync_engine``.
            warn_above (int | None): Query budget per scope. The statement
                that makes the innermost scope's count reach
                ``warn_above + 1`` is logged once, on the
                ``tempest_fastapi_sdk.db.query_counter`` logger, with the
                count and the SQL text — the likely N+1 loop. ``None``
                (default) never warns.
            warn_repeated (int | None): Times a query may run from the same
                lines of the project before it is logged, once per scope, with
                its SQL and those lines: the N+1 itself, and not only the
                request that has one. Costs a stack read per statement, so
                turn it on in development. ``None`` (default) never looks.
            level (int): Logging level for that line. Defaults to
                :data:`logging.WARNING`.

        Raises:
            ValueError: If ``warn_above`` is negative, or ``warn_repeated`` is
                below 2.
        """
        if warn_above is not None and warn_above < 0:
            raise ValueError("warn_above must be >= 0")
        if warn_repeated is not None and warn_repeated < 2:
            raise ValueError("warn_repeated must be >= 2")
        self.warn_above: int | None = warn_above
        self.warn_repeated: int | None = warn_repeated
        self.level: int = level
        self._sync_engine: Engine = _to_sync_engine(engine)
        self._attached: bool = False

    @property
    def attached(self) -> bool:
        """Whether the listeners are currently registered.

        Returns:
            bool: ``True`` between :meth:`attach` and :meth:`detach`.
        """
        return self._attached

    def attach(self) -> None:
        """Register the counting listeners on the engine.

        Idempotent — calling twice is a no-op.
        """
        if self._attached:
            return
        event.listen(self._sync_engine, "before_cursor_execute", self._before)
        event.listen(self._sync_engine, "after_cursor_execute", self._after)
        self._attached = True
        _attached_counters[0] += 1

    def detach(self) -> None:
        """Remove the counting listeners from the engine.

        Idempotent — calling twice (or before :meth:`attach`) is a no-op.
        """
        if not self._attached:
            return
        event.remove(self._sync_engine, "before_cursor_execute", self._before)
        event.remove(self._sync_engine, "after_cursor_execute", self._after)
        self._attached = False
        _attached_counters[0] -= 1

    def _before(
        self,
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        """Count the statement and stash its start time.

        The statement is counted here, not on completion, so one that
        raises still shows up in the scope's count.

        Args:
            conn (Any): The connection wrapper.
            cursor (Any): The DBAPI cursor (unused).
            statement (str): The SQL text, logged when the budget is crossed.
            parameters (Any): The bind parameters (never logged).
            context (Any): The execution context (unused).
            executemany (bool): Whether this is an ``executemany`` call.
        """
        scope = _query_scope_ctx.get()
        if scope is None:
            return
        conn.info[_START_KEY] = time.perf_counter()
        node: _QueryAccumulator | None = scope
        while node is not None:
            node.count += 1
            node = node.parent
        if self.warn_above is not None and scope.count == self.warn_above + 1:
            logger.log(
                self.level,
                "query count exceeded %d in one scope | %s",
                self.warn_above,
                " ".join(statement.split()),
                extra={
                    "query_count": scope.count,
                    "query_budget": self.warn_above,
                },
            )
        if self.warn_repeated is not None:
            self._count_repeat(conn, scope, statement, self.warn_repeated)

    def _count_repeat(
        self, conn: Any, scope: _QueryAccumulator, statement: str, limit: int
    ) -> None:
        """Count a statement by identity, and log the one that reaches the limit.

        Args:
            conn (Any): The connection, where the identity waits for
                :meth:`_after`.
            scope (_QueryAccumulator): The innermost scope.
            statement (str): The SQL text.
            limit (int): ``warn_repeated``.
        """
        conn.info.pop(_REPEAT_KEY, None)
        if is_transaction_control(statement):
            return
        key: _QueryKey = (normalize_statement(statement), query_origin())
        conn.info[_REPEAT_KEY] = key
        node: _QueryAccumulator | None = scope
        while node is not None:
            node.min_repeats = limit
            node.repeats.setdefault(key, [0, 0.0])[0] += 1
            node = node.parent
        if scope.repeats[key][0] == limit:
            sql, origin = key
            logger.log(
                self.level,
                "query repeated %d times in one scope | %s | at %s",
                limit,
                sql,
                " < ".join(origin) or "a task with no line of the project",
                extra={"query_repeats": limit, "query_origin": list(origin)},
            )

    def _after(
        self,
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        """Add the statement's elapsed time to every enclosing scope.

        Args:
            conn (Any): The connection wrapper.
            cursor (Any): The DBAPI cursor (unused).
            statement (str): The SQL text (unused).
            parameters (Any): The bind parameters (unused).
            context (Any): The execution context (unused).
            executemany (bool): Whether this was an ``executemany`` call.
        """
        start = conn.info.pop(_START_KEY, None)
        if start is None:
            return
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        key = conn.info.pop(_REPEAT_KEY, None)
        node = _query_scope_ctx.get()
        while node is not None:
            node.total_ms += elapsed_ms
            if key in node.repeats:
                node.repeats[key][1] += elapsed_ms
            node = node.parent


__all__: list[str] = [
    "QueryCounter",
    "QueryStats",
    "current_query_stats",
    "current_repeated_queries",
    "track_queries",
]
