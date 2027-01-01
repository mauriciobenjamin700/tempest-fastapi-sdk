"""Assertions on the queries a block of a test runs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.db.query_recorder import (
    DEFAULT_MIN_REPEATS,
    QueryRecording,
    record_queries,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import Engine
    from sqlalchemy.ext.asyncio import AsyncEngine


@contextmanager
def assert_no_repeated_queries(
    engine: Engine | AsyncEngine, *, min_repeats: int = DEFAULT_MIN_REPEATS
) -> Iterator[QueryRecording]:
    """Fail when the block runs the same query again and again (an N+1).

    The database needs at least ``min_repeats`` parent rows: with one row, an
    N+1 runs its query once and passes.

    Example:
        >>> with assert_no_repeated_queries(engine):
        ...     await client.get("/api/orders")

    Args:
        engine (Engine | AsyncEngine): The engine the code under test uses.
        min_repeats (int): Times the same query may not reach.

    Yields:
        QueryRecording: The recording.

    Raises:
        ValueError: When ``min_repeats`` is below 2.
        AssertionError: When a query repeats, with its SQL, its count and the
            lines of the project it came from.
    """
    if min_repeats < 2:
        raise ValueError("min_repeats must be >= 2")
    with record_queries(engine) as recording:
        yield recording
    repeated = recording.repeated(min_repeats=min_repeats)
    if repeated:
        raise AssertionError(
            f"{len(repeated)} repeated quer{'y' if len(repeated) == 1 else 'ies'} "
            f"({recording.count} statements in the block):\n"
            + "\n".join(str(query) for query in repeated)
        )


@contextmanager
def assert_max_queries(
    engine: Engine | AsyncEngine, maximum: int
) -> Iterator[QueryRecording]:
    """Fail when the block runs more statements than allowed.

    Args:
        engine (Engine | AsyncEngine): The engine the code under test uses.
        maximum (int): Largest number of statements; transaction control does
            not count.

    Yields:
        QueryRecording: The recording.

    Raises:
        ValueError: When ``maximum`` is negative.
        AssertionError: When there were more, listing them in order.
    """
    if maximum < 0:
        raise ValueError("maximum must be >= 0")
    with record_queries(engine) as recording:
        yield recording
    if recording.count > maximum:
        raise AssertionError(
            f"{recording.count} statements, at most {maximum} allowed:\n"
            + "\n".join(
                f"{number}. {query.statement}"
                + (f"\n    at {query.origin[0]}" if query.origin else "")
                for number, query in enumerate(recording.queries, 1)
            )
        )


__all__: list[str] = ["assert_max_queries", "assert_no_repeated_queries"]
