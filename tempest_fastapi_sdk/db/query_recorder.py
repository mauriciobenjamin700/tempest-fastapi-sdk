"""Find the query that repeats, and the line of the project that runs it.

:class:`~tempest_fastapi_sdk.db.query_counter.QueryCounter` says a request ran
37 statements. This module says which one ran 30 times and from where, which is
what fixing an N+1 takes: :func:`record_queries` records a block, for a test or
a script, and ``QueryCounter(warn_repeated=...)`` watches requests with the same
two functions, :func:`normalize_statement` and :func:`query_origin`.

Two statements are the same query when they differ only in values (an ``IN``
list of two and one of three included) **and** come from the same lines. Three
calls written one after another are three lines, not a loop.

The values never reach a report: bound parameters are not read, and literals
written in the SQL text are replaced.
"""

from __future__ import annotations

import re
import sys
import sysconfig
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import event

from tempest_fastapi_sdk.db.slow_query import _to_sync_engine

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection, Engine
    from sqlalchemy.ext.asyncio import AsyncEngine

DEFAULT_MIN_REPEATS: Final[int] = 3
"""Times a query runs from the same lines before it is reported."""

ORIGIN_DEPTH: Final[int] = 3
"""Frames of the project kept per query, innermost first.

One is not enough: in a service that loops over a repository method, the
innermost line is the repository's and the loop is the next one.
"""

_PLACEHOLDER: Final[str] = (
    r"(?:\?|%\(\w+\)s|%s|\$\d+(?:::\w+(?: \w+)*(?:\([\d?, ]*\))?)?|:\w+)"
)
_LITERAL: Final[re.Pattern[str]] = re.compile(r"'(?:[^']|'')*'")
_NUMBER: Final[re.Pattern[str]] = re.compile(r"(?<![\w$:.\"])\d+(?:\.\d+)?\b")
_VALUE_LIST: Final[re.Pattern[str]] = re.compile(
    rf"\(\s*{_PLACEHOLDER}(?:\s*,\s*{_PLACEHOLDER})*\s*\)"
)
_ROW_LIST: Final[re.Pattern[str]] = re.compile(r"\(\?\)(?:\s*,\s*\(\?\))+")
_TRANSACTION: Final[re.Pattern[str]] = re.compile(
    r"\s*(?:BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|START\s+TRANSACTION)\b",
    re.IGNORECASE,
)

_SDK_ROOT: Final[str] = str(Path(__file__).resolve().parent.parent) + "/"
_PYTHON_ROOTS: Final[tuple[str, ...]] = tuple(
    {
        f"{sysconfig.get_path('stdlib')}/",
        f"{sysconfig.get_path('platstdlib')}/",
        f"{sysconfig.get_path('scripts')}/",
    }
)


@lru_cache(maxsize=2048)
def normalize_statement(statement: str) -> str:
    """Reduce a statement to what identifies it, without any value.

    Args:
        statement (str): The SQL text the driver received.

    Returns:
        str: One line, with literals and value lists replaced by ``?``.
    """
    text = _LITERAL.sub("?", " ".join(statement.split()))
    text = _NUMBER.sub("?", text)
    return _ROW_LIST.sub("(?)", _VALUE_LIST.sub("(?)", text))


def is_transaction_control(statement: str) -> bool:
    """Tell whether a statement only opens or closes a transaction.

    Args:
        statement (str): The SQL text.

    Returns:
        bool: ``True`` for ``BEGIN``, ``SAVEPOINT`` and the like.
    """
    return _TRANSACTION.match(statement) is not None


@lru_cache(maxsize=4096)
def _is_project_file(filename: str) -> bool:
    """Tell whether a source file belongs to the project being measured.

    Args:
        filename (str): ``co_filename`` of a frame.

    Returns:
        bool: ``False`` for installed packages and their console scripts, the
        standard library, this SDK and code without a file.
    """
    path = filename.replace("\\", "/")
    return not (
        path.startswith(("<", _SDK_ROOT, *_PYTHON_ROOTS))
        or "/site-packages/" in path
        or "/dist-packages/" in path
    )


def _display_path(filename: str) -> str:
    """Shorten a path for a report.

    Args:
        filename (str): Absolute path.

    Returns:
        str: The path relative to the working directory, when inside it.
    """
    try:
        return str(Path(filename).relative_to(Path.cwd()))
    except ValueError:
        return filename


def _stacks() -> Iterator[FrameType]:
    """Walk the running stack, then the one that is awaiting it.

    ``AsyncEngine`` runs the driver inside a greenlet, whose own stack stops at
    SQLAlchemy. The project's code is suspended in the parent greenlet.

    Yields:
        FrameType: Frames, innermost first.
    """
    frame: FrameType | None = sys._getframe(1)
    module = sys.modules.get("greenlet")
    current: Any = module.getcurrent() if module is not None else None
    while True:
        while frame is not None:
            yield frame
            frame = frame.f_back
        current = getattr(current, "parent", None)
        if current is None:
            return
        frame = current.gr_frame


def query_origin() -> tuple[str, ...]:
    """Name the lines of the project that led to the current statement.

    Call it from a SQLAlchemy event listener.

    Returns:
        tuple[str, ...]: Up to :data:`ORIGIN_DEPTH` entries such as
        ``"src/services/order.py:41 in list_orders"``, innermost first. Empty
        when a task runs the SDK's or a library's coroutine directly
        (``asyncio.gather(*(repository.get(i) for i in ids))``): the stack of
        that task has no line of the project.
    """
    found: list[str] = []
    for frame in _stacks():
        code = frame.f_code
        if _is_project_file(code.co_filename):
            found.append(
                f"{_display_path(code.co_filename)}:{frame.f_lineno} in {code.co_name}"
            )
            if len(found) == ORIGIN_DEPTH:
                break
    return tuple(found)


@dataclass(slots=True)
class RecordedQuery:
    """One statement a :func:`record_queries` block saw.

    Attributes:
        statement (str): The normalized SQL.
        origin (tuple[str, ...]): See :func:`query_origin`.
        elapsed_ms (float): Time in the driver, in milliseconds; ``0.0`` when
            the statement raised.
    """

    statement: str
    origin: tuple[str, ...]
    elapsed_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class RepeatedQuery:
    """A query that ran several times from the same lines.

    Attributes:
        statement (str): The normalized SQL.
        count (int): Times it ran.
        total_ms (float): Time in the driver, added up, in milliseconds.
        origin (tuple[str, ...]): See :func:`query_origin`.
    """

    statement: str
    count: int
    total_ms: float
    origin: tuple[str, ...]

    def __str__(self) -> str:
        """Describe the query for a terminal or a test failure.

        Returns:
            str: Count, time, SQL and one line per frame.
        """
        origin = self.origin or ("(no line of the project in this task's stack)",)
        return (
            f"{self.count}x in {self.total_ms:.1f} ms: {self.statement}\n"
            + "\n".join(f"    at {line}" for line in origin)
        )


@dataclass(slots=True)
class QueryRecording:
    """The statements of a :func:`record_queries` block, in order.

    Attributes:
        queries (list[RecordedQuery]): The statements, transaction control
            left out. Grows while the block runs.
    """

    queries: list[RecordedQuery] = field(default_factory=list)

    @property
    def count(self) -> int:
        """Count the statements recorded so far.

        Returns:
            int: The number of statements; an ``executemany`` counts once.
        """
        return len(self.queries)

    def repeated(
        self, *, min_repeats: int = DEFAULT_MIN_REPEATS
    ) -> list[RepeatedQuery]:
        """Group the statements that ran several times from the same lines.

        Args:
            min_repeats (int): Smallest count to report.

        Returns:
            list[RepeatedQuery]: The most repeated first.

        Raises:
            ValueError: When ``min_repeats`` is below 2.
        """
        if min_repeats < 2:
            raise ValueError("min_repeats must be >= 2")
        groups: dict[tuple[str, tuple[str, ...]], list[float]] = {}
        for query in self.queries:
            groups.setdefault((query.statement, query.origin), []).append(
                query.elapsed_ms
            )
        return sorted(
            (
                RepeatedQuery(statement, len(times), sum(times), origin)
                for (statement, origin), times in groups.items()
                if len(times) >= min_repeats
            ),
            key=lambda query: query.count,
            reverse=True,
        )


_recording_ctx: ContextVar[QueryRecording | None] = ContextVar(
    "tempest_query_recording", default=None
)


@contextmanager
def record_task_queries() -> Iterator[QueryRecording]:
    """Record what the current task runs, on every engine of the process.

    For measuring a request without naming the application's engine, and
    without counting what its background loops run meanwhile. Tasks and worker
    threads started inside the block are included.

    Yields:
        QueryRecording: The recording, readable during and after the block.
    """
    from sqlalchemy.engine import Engine

    with _record(Engine, of_task=True) as recording:
        token = _recording_ctx.set(recording)
        try:
            yield recording
        finally:
            _recording_ctx.reset(token)


@contextmanager
def record_queries(engine: Engine | AsyncEngine) -> Iterator[QueryRecording]:
    """Record every statement an engine runs while the block is open.

    It records the engine, not the task: a request served to a test client
    inside the block is included, and so is anything else using the engine at
    the same time. Reading the stack on each statement makes it a tool for
    tests and scripts; for a service use ``QueryCounter``.

    Example:
        >>> with record_queries(engine) as recording:
        ...     await service.list_orders()
        >>> for query in recording.repeated():
        ...     print(query)

    Args:
        engine (Engine | AsyncEngine): The engine to record.

    Yields:
        QueryRecording: The recording, readable during and after the block.
    """
    with _record(_to_sync_engine(engine)) as recording:
        yield recording


@contextmanager
def _record(
    target: Engine | type[Engine], *, of_task: bool = False
) -> Iterator[QueryRecording]:
    """Listen to ``target`` while the block runs.

    Args:
        target (Engine | type[Engine]): One engine, or the class for them all.
        of_task (bool): Skip statements of other tasks.

    Yields:
        QueryRecording: The recording.
    """
    recording = QueryRecording()
    key = f"_tempest_query_recorder_{id(recording)}"

    def before(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        """Record the statement and when it started.

        Args:
            conn (Connection): The connection.
            cursor (object): Unused.
            statement (str): The SQL text.
            parameters (object): Unused, so no value is ever kept.
            context (object): Unused.
            executemany (bool): Unused.
        """
        conn.info.pop(key, None)
        if is_transaction_control(statement):
            return
        if of_task and _recording_ctx.get() is not recording:
            return
        query = RecordedQuery(normalize_statement(statement), query_origin())
        recording.queries.append(query)
        conn.info[key] = (query, time.perf_counter())

    def after(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        """Add the time the statement took.

        Args:
            conn (Connection): The connection.
            cursor (object): Unused.
            statement (str): Unused.
            parameters (object): Unused.
            context (object): Unused.
            executemany (bool): Unused.
        """
        started = conn.info.pop(key, None)
        if started is not None:
            query, at = started
            query.elapsed_ms = (time.perf_counter() - at) * 1000.0

    event.listen(target, "before_cursor_execute", before)
    event.listen(target, "after_cursor_execute", after)
    try:
        yield recording
    finally:
        event.remove(target, "before_cursor_execute", before)
        event.remove(target, "after_cursor_execute", after)


__all__: list[str] = [
    "DEFAULT_MIN_REPEATS",
    "ORIGIN_DEPTH",
    "QueryRecording",
    "RecordedQuery",
    "RepeatedQuery",
    "is_transaction_control",
    "normalize_statement",
    "query_origin",
    "record_queries",
    "record_task_queries",
]
