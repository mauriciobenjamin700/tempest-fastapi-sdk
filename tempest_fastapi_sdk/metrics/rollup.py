"""Consolidate Redis latency windows into a database table, and read them back.

:class:`RedisLatencyStore` keeps short windows (a minute) for an hour or so.
:class:`LatencyRollup` moves the closed ones into a table the service owns,
one row per ``(key, labels, window_start)`` at a coarser granularity (an
hour), keeps them for ``retention_days``, and answers
:meth:`~LatencyRollup.summarize` / :meth:`~LatencyRollup.series` from that
table with the same :class:`LatencySummary` / :class:`LatencyPoint` shapes the
store returns: each row is read back as a :class:`LatencyWindow` and merged by
:func:`summarize_windows`, so the percentile math is the store's.

The table is the consumer's model composed with :class:`LatencySummaryMixin`::

    class RouteLatencyModel(BaseModel, LatencySummaryMixin):
        __tablename__ = "route_latency"
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from pydantic import JsonValue
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    Index,
    Integer,
    String,
    UniqueConstraint,
    select,
    update,
)
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
from tempest_fastapi_sdk.db.datetime_type import UtcDateTime
from tempest_fastapi_sdk.db.retention import _as_manager, _mapper_of, purge_older_than
from tempest_fastapi_sdk.metrics.latency import (
    LatencyPoint,
    LatencySummary,
    LatencyWindow,
    UnrolledWindow,
    labels_match,
    summarize_windows,
)
from tempest_fastapi_sdk.metrics.redis_latency import RedisLatencyStore

LATENCY_KEY_MAX_LENGTH: Final[int] = 200
"""Length of the ``key`` column of :class:`LatencySummaryMixin`."""

READ_PARTITION_ROWS: Final[int] = 500
"""Rows :meth:`LatencyRollup.windows` converts between two yields to the loop."""

THREAD_MERGE_MIN_WINDOWS: Final[int] = 2000
"""From this many windows on, :meth:`LatencyRollup.summarize` and
:meth:`LatencyRollup.series` merge them in :func:`asyncio.to_thread`."""

_WINDOW_COLUMNS: Final[tuple[str, ...]] = (
    "key",
    "labels",
    "window_start",
    "window_seconds",
    "count",
    "errors",
    "sum_ms",
    "min_ms",
    "max_ms",
    "max_exemplar",
    "buckets",
)
"""Columns a read selects: only what :class:`LatencyWindow` needs."""

_GroupKey = tuple[str, str, int]
"""``(key, labels_hash, window_start epoch)``: one summary row."""


def canonical_labels_hash(labels: Mapping[str, str] | None) -> str:
    """Hash a label set canonically, for the unique key of a summary row.

    The labels are rendered as JSON with sorted keys and no spaces (the same
    canonical form the Redis store uses for its members) and hashed with
    SHA-256, so ``{"b": "2", "a": "1"}`` and ``{"a": "1", "b": "2"}`` give
    the same digest.

    Args:
        labels (Mapping[str, str] | None): The labels; ``None`` is empty.

    Returns:
        str: 64 lowercase hex characters.
    """
    canonical = json.dumps(
        {str(name): str(value) for name, value in sorted((labels or {}).items())},
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LatencySummaryMixin:
    """Columns of a latency summary table, one row per series and period.

    Compose it with :class:`~tempest_fastapi_sdk.BaseModel`, which brings
    ``id``, ``created_at`` and ``updated_at``::

        class RouteLatencyModel(BaseModel, LatencySummaryMixin):
            __tablename__ = "route_latency"

    The row's identity is ``(key, labels_hash, window_start)``, enforced by a
    unique constraint. The labels are matched by ``labels_hash`` (SHA-256 of
    the canonical JSON, :func:`canonical_labels_hash`) rather than by the ``labels``
    column itself: a unique constraint on a JSON column is refused by
    PostgreSQL's ``json`` type, and JSON text equality depends on key order
    and spacing. A fixed-width string compares the same on SQLite and
    PostgreSQL. Two more indexes serve the reads: ``(key, window_start)`` for
    :meth:`LatencyRollup.summarize` / :meth:`LatencyRollup.series`, and
    ``window_start`` alone for :meth:`LatencyRollup.purge`.

    A model that declares its own ``__table_args__`` replaces these; keep the
    unique constraint, which :meth:`LatencyRollup.flush` relies on to refuse a
    second writer.

    Attributes:
        key (str): What was measured (``"http.request"``).
        labels (dict[str, str]): The series' labels.
        labels_hash (str): :func:`canonical_labels_hash` of ``labels``.
        window_start (datetime): Start of the period, aligned to the
            rollup granularity, timezone-aware UTC.
        window_seconds (int): Length of the period.
        count (int): Observations.
        errors (int): Observations whose outcome was not ``"ok"``.
        sum_ms (float): Sum of the durations in milliseconds.
        min_ms (float): Smallest duration.
        max_ms (float): Largest duration.
        max_exemplar (dict[str, JsonValue] | None): Attributes of the
            observation that set ``max_ms``.
        buckets (dict[str, int]): Observations per band, keyed like
            :attr:`LatencyWindow.buckets`.
        pending_windows (list[dict[str, JsonValue]] | None): The Redis
            windows the last flush added to this row, kept until their
            deletion from Redis is confirmed (see :meth:`LatencyRollup.flush`).
        ack_pending (bool): Whether ``pending_windows`` still awaits that
            confirmation.
    """

    key: Mapped[str] = mapped_column(
        String(LATENCY_KEY_MAX_LENGTH), nullable=False, doc="Metric key."
    )
    labels: Mapped[dict[str, str]] = mapped_column(
        JSON, nullable=False, default=dict, doc="Series labels."
    )
    labels_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, doc="SHA-256 of the canonical labels JSON."
    )
    window_start: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, doc="Period start, aligned to the granularity."
    )
    window_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, doc="Period length in seconds."
    )
    count: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, doc="Observations."
    )
    errors: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, doc="Observations not ok."
    )
    sum_ms: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, doc="Sum of the durations."
    )
    min_ms: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, doc="Smallest duration."
    )
    max_ms: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, doc="Largest duration."
    )
    max_exemplar: Mapped[dict[str, JsonValue] | None] = mapped_column(
        JSON, nullable=True, default=None, doc="Exemplar of the maximum."
    )
    buckets: Mapped[dict[str, int]] = mapped_column(
        JSON, nullable=False, default=dict, doc="Observations per band."
    )
    pending_windows: Mapped[list[dict[str, JsonValue]] | None] = mapped_column(
        JSON,
        nullable=True,
        default=None,
        doc="Redis windows added by the last flush, until their ack.",
    )
    ack_pending: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
        doc="Whether pending_windows awaits its Redis ack.",
    )

    @declared_attr.directive
    def __table_args__(cls) -> tuple[Any, ...]:  # noqa: N805
        """Declare the identity constraint and the read indexes per subclass.

        Built per subclass because a constraint instance binds to exactly
        one table. Names come from the metadata naming convention.

        Returns:
            tuple[Any, ...]: The ``(key, labels_hash, window_start)`` unique
            constraint and the ``(key, window_start)`` and ``window_start``
            indexes.
        """
        return (
            UniqueConstraint("key", "labels_hash", "window_start"),
            Index(None, "key", "window_start"),
            Index(None, "window_start"),
        )


def _window_to_json(
    window: LatencyWindow, rolled_count: int | None = None
) -> dict[str, JsonValue]:
    """Serialize a window for :attr:`LatencySummaryMixin.pending_windows`.

    Args:
        window (LatencyWindow): The window as read from Redis.
        rolled_count (int | None): The mark it was read against, for a
            window kept in Redis (``keep_windows=True``); ``None`` for one
            that is deleted after the commit.

    Returns:
        dict[str, JsonValue]: Every field; ``start`` as epoch seconds, and
        ``rolled_count`` when given.
    """
    extra: dict[str, JsonValue] = (
        {} if rolled_count is None else {"rolled_count": rolled_count}
    )
    return {
        **extra,
        "key": window.key,
        "labels": dict(window.labels),
        "start": int(window.start.timestamp()),
        "window_seconds": window.window_seconds,
        "count": window.count,
        "errors": window.errors,
        "sum_ms": window.sum_ms,
        "min_ms": window.min_ms,
        "max_ms": window.max_ms,
        "max_exemplar": window.max_exemplar,
        "buckets": dict(window.buckets),
    }


def _window_from_json(data: Mapping[str, Any]) -> LatencyWindow:
    """Read back a window written by :func:`_window_to_json`.

    Args:
        data (Mapping[str, Any]): The stored object.

    Returns:
        LatencyWindow: The window, equal to the one serialized.
    """
    exemplar = data.get("max_exemplar")
    return LatencyWindow(
        key=str(data["key"]),
        labels={str(k): str(v) for k, v in dict(data["labels"]).items()},
        start=datetime.fromtimestamp(int(data["start"]), UTC),
        window_seconds=int(data["window_seconds"]),
        count=int(data["count"]),
        errors=int(data["errors"]),
        sum_ms=float(data["sum_ms"]),
        min_ms=float(data["min_ms"]),
        max_ms=float(data["max_ms"]),
        max_exemplar=dict(exemplar) if isinstance(exemplar, dict) else None,
        buckets={str(k): int(v) for k, v in dict(data["buckets"]).items()},
    )


def _row_to_window(row: LatencySummaryMixin | Row[Any]) -> LatencyWindow:
    """Read a summary row as a window, for :func:`summarize_windows`.

    Args:
        row (LatencySummaryMixin | Row[Any]): The mapped row, or a result row
            selected with :data:`_WINDOW_COLUMNS`, in that order.

    Returns:
        LatencyWindow: Its numbers, with ``start`` in UTC.
    """
    if isinstance(row, LatencySummaryMixin):
        values = tuple(getattr(row, name) for name in _WINDOW_COLUMNS)
    else:
        values = tuple(row)
    (key, labels, start, seconds, count, errors, sum_ms, min_ms, max_ms) = values[:9]
    exemplar, buckets = values[9:]
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    return LatencyWindow(
        key=key,
        labels=dict(labels or {}),
        start=start.astimezone(UTC),
        window_seconds=seconds,
        count=count,
        errors=errors,
        sum_ms=sum_ms,
        min_ms=min_ms,
        max_ms=max_ms,
        max_exemplar=exemplar,
        buckets=dict(buckets or {}),
    )


def _merge_steps(windows: Sequence[LatencyWindow], step: int) -> list[LatencyPoint]:
    """Group windows by epoch-aligned step and summarize each step.

    Pure CPU work, so :meth:`LatencyRollup.series` runs it in a thread when
    there are many windows.

    Args:
        windows (Sequence[LatencyWindow]): The windows, any order.
        step (int): Step length in seconds.

    Returns:
        list[LatencyPoint]: One point per step that has data, oldest first.
    """
    grouped: dict[int, list[LatencyWindow]] = {}
    for window in windows:
        bucket = int(window.start.timestamp() // step) * step
        grouped.setdefault(bucket, []).append(window)
    return [
        LatencyPoint(
            start=datetime.fromtimestamp(bucket, UTC),
            summary=summarize_windows(grouped[bucket]),
        )
        for bucket in sorted(grouped)
    ]


def _as_seconds(value: int | timedelta, name: str) -> int:
    """Turn a duration into whole positive seconds.

    Args:
        value (int | timedelta): Seconds, or a ``timedelta``.
        name (str): Parameter name, for the error.

    Returns:
        int: The seconds.

    Raises:
        ValueError: When the duration is not a positive whole number of
            seconds.
    """
    seconds = value.total_seconds() if isinstance(value, timedelta) else value
    if seconds <= 0 or seconds != int(seconds):
        raise ValueError(f"{name} must be a positive whole number of seconds")
    return int(seconds)


def _epoch(moment: datetime, name: str) -> float:
    """Return epoch seconds of an aware datetime.

    Args:
        moment (datetime): The instant.
        name (str): Parameter name, for the error.

    Returns:
        float: Epoch seconds.

    Raises:
        ValueError: When ``moment`` is naive.
    """
    if moment.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return moment.timestamp()


class LatencyRollup:
    """Move closed latency windows from Redis into a table, and read them back.

    :meth:`flush` consolidates, :meth:`purge` applies the retention, and
    :meth:`summarize` / :meth:`series` answer like the store does, over weeks
    instead of the store's TTL. Schedule :meth:`flush` every few minutes and
    :meth:`purge` once a day (see the recipe).

    Run one :meth:`flush` at a time across the deployment: two flushers read
    the same Redis windows and both add them. Calls on the same instance are
    serialized by an :class:`asyncio.Lock`; across processes, schedule it
    with the task scheduler's lease (``tq.lifespan(scheduler=True)``), which
    fires each schedule once.

    By default :meth:`flush` deletes from Redis each window it consolidated,
    so the store it reads cannot also serve a page over the recent hours.
    With ``keep_windows=True`` it marks them instead
    (:meth:`RedisLatencyStore.mark_rolled`): they stay readable until the
    store's TTL, and observations that reach a marked window later are
    consolidated by the next flush into the same row.
    """

    def __init__(
        self,
        *,
        store: RedisLatencyStore,
        model: type[LatencySummaryMixin],
        db: AsyncDatabaseManager | async_sessionmaker[AsyncSession],
        granularity: int | timedelta = timedelta(hours=1),
        retention_days: float = 365,
        sample_model: type[object] | None = None,
        sample_retention_days: float | None = None,
        sample_column: str = "created_at",
        batch_size: int = 1000,
        keep_windows: bool = False,
    ) -> None:
        """Configure the rollup.

        Args:
            store (RedisLatencyStore): Where the windows come from.
            model (type[LatencySummaryMixin]): The mapped summary model.
            db (AsyncDatabaseManager | async_sessionmaker[AsyncSession]): The
                database of ``model``: the SDK's manager, or the service's own
                ``async_sessionmaker``, adopted with
                :meth:`~tempest_fastapi_sdk.db.AsyncDatabaseManager.from_session_maker`
                (same engine and pool, no second connection pool).
            granularity (int | timedelta): Period of one summary row, in
                seconds or as a ``timedelta``; a multiple of the store's
                ``window_seconds``, so no window straddles two rows. Rows
                start at epoch-aligned multiples of it (UTC).
            retention_days (float): Summary rows whose period started longer
                ago than this are deleted by :meth:`purge`.
            sample_model (type[object] | None): A mapped model of individual
                samples (slow requests) that :meth:`purge` also trims.
            sample_retention_days (float | None): Retention of
                ``sample_model``; ``None`` uses ``retention_days``.
            sample_column (str): Timestamp column of ``sample_model``.
            batch_size (int): Windows read from Redis per transaction, and
                rows deleted per transaction by :meth:`purge`.
            keep_windows (bool): Mark the consolidated windows in Redis
                instead of deleting them, so pages that read the store keep
                seeing them until its TTL. Each flush then reads every closed
                window still in Redis, so its cost follows the store's TTL.

        Raises:
            TypeError: When ``model`` or ``sample_model`` is not mapped.
            ValueError: When ``granularity`` is not a positive multiple of the
                store's window, a retention is negative, ``batch_size`` is not
                positive, ``sample_column`` is not a column of
                ``sample_model``, or a session factory is not bound to an
                ``AsyncEngine``.
        """
        seconds = _as_seconds(granularity, "granularity")
        if seconds % store.window_seconds != 0:
            raise ValueError(
                f"granularity ({seconds}s) must be a multiple of the store's "
                f"window_seconds ({store.window_seconds}s)"
            )
        if retention_days < 0 or (
            sample_retention_days is not None and sample_retention_days < 0
        ):
            raise ValueError("retention days must be >= 0")
        if batch_size <= 0:
            raise ValueError("batch_size must be > 0")
        _mapper_of(model)
        if sample_model is not None and sample_column not in (
            _mapper_of(sample_model).columns
        ):
            raise ValueError(f"{sample_model.__name__} has no column {sample_column!r}")
        self.store: RedisLatencyStore = store
        self.model: type[LatencySummaryMixin] = model
        self.db: AsyncDatabaseManager = _as_manager(db)
        self.granularity_seconds: int = seconds
        self.retention_days: float = float(retention_days)
        self.sample_model: type[object] | None = sample_model
        self.sample_retention_days: float = float(
            retention_days if sample_retention_days is None else sample_retention_days
        )
        self.sample_column: str = sample_column
        self.batch_size: int = batch_size
        self.keep_windows: bool = keep_windows
        self._lock: asyncio.Lock = asyncio.Lock()

    def _period_start(self, start: datetime) -> int:
        """Return the epoch second of the summary row a window belongs to.

        Args:
            start (datetime): Window start.

        Returns:
            int: Start of its period, aligned to the granularity.
        """
        step = self.granularity_seconds
        return int(start.timestamp() // step) * step

    async def _ack_pending(self) -> int:
        """Replay in Redis what a previous flush committed but did not ack.

        A journal entry with a ``rolled_count`` was kept in Redis
        (``keep_windows=True``) and its mark is replayed, which applies at
        most once; any other entry's deletion is replayed.

        Returns:
            int: Windows whose deletion or mark was replayed.
        """
        async with self.db.transaction() as session:
            rows = (
                (
                    await session.execute(
                        select(self.model).where(self.model.ack_pending.is_(True))
                    )
                )
                .scalars()
                .all()
            )
            entries = [item for row in rows for item in (row.pending_windows or [])]
        deleted = [
            _window_from_json(item) for item in entries if "rolled_count" not in item
        ]
        marked = [
            UnrolledWindow(
                window=_window_from_json(item),
                rolled_count=int(str(item["rolled_count"])),
            )
            for item in entries
            if "rolled_count" in item
        ]
        if deleted:
            await self.store.delete_windows(deleted)
        if marked:
            await self.store.mark_rolled(marked)
        await self._clear_pending()
        return len(entries)

    async def _clear_pending(self) -> None:
        """Mark every row's pending windows as acknowledged."""
        async with self.db.transaction() as session:
            await session.execute(
                update(self.model)
                .where(self.model.ack_pending.is_(True))
                .values(pending_windows=None, ack_pending=False)
            )

    async def _consolidate(
        self,
        windows: Sequence[LatencyWindow],
        rolled_counts: Sequence[int] | None = None,
    ) -> None:
        """Add windows to their summary rows in one transaction.

        Args:
            windows (Sequence[LatencyWindow]): Windows read from Redis.
            rolled_counts (Sequence[int] | None): The mark each window was
                read against, kept in the journal when the windows stay in
                Redis; ``None`` when they are deleted.
        """
        marks: dict[int, int] = (
            {}
            if rolled_counts is None
            else {id(w): c for w, c in zip(windows, rolled_counts, strict=True)}
        )
        groups: dict[_GroupKey, list[LatencyWindow]] = {}
        for window in windows:
            group = (
                window.key,
                canonical_labels_hash(window.labels),
                self._period_start(window.start),
            )
            groups.setdefault(group, []).append(window)
        keys = sorted({group[0] for group in groups})
        hashes = sorted({group[1] for group in groups})
        starts = sorted({group[2] for group in groups})
        async with self.db.transaction() as session:
            found = (
                (
                    await session.execute(
                        select(self.model).where(
                            self.model.key.in_(keys),
                            self.model.labels_hash.in_(hashes),
                            self.model.window_start.in_(
                                [datetime.fromtimestamp(s, UTC) for s in starts]
                            ),
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing: dict[_GroupKey, LatencySummaryMixin] = {
                (
                    row.key,
                    row.labels_hash,
                    self._period_start(_row_to_window(row).start),
                ): row
                for row in found
            }
            for group, members in groups.items():
                row = existing.get(group)
                parts = [_row_to_window(row)] if row is not None else []
                merged = summarize_windows([*parts, *members])
                if row is None:
                    if merged.count == 0:
                        continue
                    row = self.model()
                    row.key = group[0]
                    row.labels = dict(members[0].labels)
                    row.labels_hash = group[1]
                    row.window_start = datetime.fromtimestamp(group[2], UTC)
                    row.window_seconds = self.granularity_seconds
                    session.add(row)
                if merged.count > 0:
                    row.count = merged.count
                    row.errors = merged.errors
                    row.sum_ms = merged.sum_ms
                    row.min_ms = float(merged.min_ms or 0.0)
                    row.max_ms = float(merged.max_ms or 0.0)
                    row.max_exemplar = merged.max_exemplar
                    row.buckets = dict(merged.buckets)
                row.pending_windows = [
                    _window_to_json(w, marks.get(id(w))) for w in members
                ]
                row.ack_pending = True

    async def flush(self) -> int:
        """Consolidate every closed window from Redis into the table.

        Each batch of up to ``batch_size`` windows from
        :meth:`RedisLatencyStore.closed_windows` is grouped by series and
        period and added to its row in one transaction: counts, errors, sums
        and bands add up, the minimum is the smallest, the maximum the
        largest with its exemplar. The windows a row received are written in
        the same transaction to its ``pending_windows``. Only after the
        commit are they deleted from Redis
        (:meth:`RedisLatencyStore.delete_windows`, which removes exactly what
        was read), and then the pending marks are cleared. Batches repeat
        until Redis has no closed window left.

        Failure between the steps:

        * Before the commit: nothing was written and nothing deleted; the
          next flush reads the same windows.
        * After the commit, before the Redis delete: the next flush first
          replays the delete from ``pending_windows``, then reads, so the
          windows are not added twice.
        * After the delete, before the marks are cleared: the replay deletes
          windows that are already gone, which changes nothing, unless a
          worker flushed new observations into the same Redis window in
          between; those are then removed without being consolidated. This
          needs a crash in that gap and a write to an already closed window,
          which ``closed_windows`` makes rare.

        With ``keep_windows=True`` the same steps read
        :meth:`RedisLatencyStore.unrolled_windows` and mark
        (:meth:`RedisLatencyStore.mark_rolled`) instead of deleting. A mark
        applies only while the window still carries the mark it was read
        against, so a replay after a crash anywhere after the commit
        changes nothing, and the third case above does not exist.

        Returns:
            int: Redis windows consolidated (not counting replayed acks).
        """
        async with self._lock:
            await self._ack_pending()
            consolidated = 0
            while True:
                if self.keep_windows:
                    items = await self.store.unrolled_windows(limit=self.batch_size)
                    windows = [item.window for item in items]
                    if not windows:
                        break
                    await self._consolidate(
                        windows, [item.rolled_count for item in items]
                    )
                    await self.store.mark_rolled(items)
                else:
                    windows = await self.store.closed_windows(limit=self.batch_size)
                    if not windows:
                        break
                    await self._consolidate(windows)
                    await self.store.delete_windows(windows)
                await self._clear_pending()
                consolidated += len(windows)
                if len(windows) < self.batch_size:
                    break
            return consolidated

    async def purge(self, *, now: datetime | None = None) -> int:
        """Delete summary rows and samples older than their retention.

        Summary rows go by ``window_start`` (the period they describe, so a
        late consolidation of an old period does not extend its life);
        samples by ``sample_column``. Both in batches of ``batch_size`` (see
        :func:`~tempest_fastapi_sdk.db.purge_older_than`).

        Args:
            now (datetime | None): Reference instant, timezone-aware; ``None``
                uses the current UTC time.

        Returns:
            int: Rows deleted from both tables.
        """
        deleted = await purge_older_than(
            self.db,
            self.model,
            "window_start",
            days=self.retention_days,
            batch_size=self.batch_size,
            now=now,
        )
        if self.sample_model is not None:
            deleted += await purge_older_than(
                self.db,
                self.sample_model,
                self.sample_column,
                days=self.sample_retention_days,
                batch_size=self.batch_size,
                now=now,
            )
        return deleted

    async def windows(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> list[LatencyWindow]:
        """List the summary rows of a key that start in ``[start, end)``, as windows.

        The period containing ``start`` is included, as the store does. Only
        the columns a window needs are selected, without loading the model,
        in batches of :data:`READ_PARTITION_ROWS` rows with a yield to the
        event loop between batches, so weeks of rows do not stall it.

        Args:
            key (str): The metric key.
            start (datetime): Range start, timezone-aware.
            end (datetime): Range end (exclusive), timezone-aware.
            labels (Mapping[str, str] | None): Pairs every series must carry
                (a subset match); ``None`` takes every series of the key.

        Returns:
            list[LatencyWindow]: Oldest first; empty when nothing matches.

        Raises:
            ValueError: When ``start`` or ``end`` is naive.
        """
        step = self.granularity_seconds
        low = math.floor(_epoch(start, "start") / step) * step
        high = _epoch(end, "end")
        columns = [getattr(self.model, name) for name in _WINDOW_COLUMNS]
        statement = (
            select(*columns)
            .where(
                self.model.key == key,
                self.model.window_start >= datetime.fromtimestamp(low, UTC),
                self.model.window_start < datetime.fromtimestamp(high, UTC),
            )
            .order_by(self.model.window_start)
            .execution_options(yield_per=READ_PARTITION_ROWS)
        )
        found: list[LatencyWindow] = []
        async with self.db.transaction() as session:
            result = await session.stream(statement)
            async for partition in result.partitions():
                for row in partition:
                    window = _row_to_window(row)
                    if labels_match(window.labels, labels):
                        found.append(window)
                await asyncio.sleep(0)
        return found

    async def keys(
        self,
        prefix: str = "",
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[str]:
        """List the keys that have summary rows, by prefix.

        One ``SELECT DISTINCT key`` on the table, served by the
        ``(key, window_start)`` index.

        Args:
            prefix (str): Plain-text prefix every key must start with
                (``"tasks."``; ``%`` and ``_`` match themselves); ``""``
                lists all.
            start (datetime | None): Only keys with a row whose period starts
                at or after this, timezone-aware; ``None`` for no lower bound.
            end (datetime | None): Only keys with a row whose period starts
                before this, timezone-aware; ``None`` for no upper bound.

        Returns:
            list[str]: The keys, sorted; empty when none matches.

        Raises:
            ValueError: When ``start`` or ``end`` is naive.
        """
        statement = select(self.model.key).distinct().order_by(self.model.key)
        if prefix:
            statement = statement.where(
                self.model.key.startswith(prefix, autoescape=True)
            )
        if start is not None:
            low = datetime.fromtimestamp(_epoch(start, "start"), UTC)
            statement = statement.where(self.model.window_start >= low)
        if end is not None:
            high = datetime.fromtimestamp(_epoch(end, "end"), UTC)
            statement = statement.where(self.model.window_start < high)
        async with self.db.transaction() as session:
            return list((await session.execute(statement)).scalars().all())

    async def summarize(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> LatencySummary:
        """Merge every matching summary row in a time range.

        Same shape as :meth:`RedisLatencyStore.summarize`; percentiles come
        from the merged histogram (:func:`summarize_windows`), merged in
        :func:`asyncio.to_thread` from :data:`THREAD_MERGE_MIN_WINDOWS`
        windows on.

        Args:
            key (str): The metric key.
            start (datetime): Range start, timezone-aware.
            end (datetime): Range end (exclusive), timezone-aware.
            labels (Mapping[str, str] | None): Pairs every series must carry;
                ``None`` merges every series of the key.

        Returns:
            LatencySummary: The merged numbers.

        Raises:
            ValueError: When ``start`` or ``end`` is naive.
        """
        windows = await self.windows(key, start=start, end=end, labels=labels)
        if len(windows) >= THREAD_MERGE_MIN_WINDOWS:
            return await asyncio.to_thread(summarize_windows, windows)
        return summarize_windows(windows)

    async def series(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
        step_seconds: int | None = None,
    ) -> list[LatencyPoint]:
        """Summarize a time range step by step, for a chart.

        Args:
            key (str): The metric key.
            start (datetime): Range start, timezone-aware.
            end (datetime): Range end (exclusive), timezone-aware.
            labels (Mapping[str, str] | None): Pairs every series must carry.
            step_seconds (int | None): Step length; ``None`` uses the
                granularity. Rows are grouped by the epoch-aligned step their
                period starts in, so a step shorter than the granularity
                yields one point per row.

        Returns:
            list[LatencyPoint]: One point per step that has data, oldest
            first; steps without data are left out.

        Raises:
            ValueError: When ``step_seconds`` is not positive, or ``start``
                or ``end`` is naive.
        """
        step = self.granularity_seconds if step_seconds is None else int(step_seconds)
        if step <= 0:
            raise ValueError("step_seconds must be > 0")
        windows = await self.windows(key, start=start, end=end, labels=labels)
        if len(windows) >= THREAD_MERGE_MIN_WINDOWS:
            return await asyncio.to_thread(_merge_steps, windows, step)
        return _merge_steps(windows, step)


__all__: list[str] = [
    "LATENCY_KEY_MAX_LENGTH",
    "READ_PARTITION_ROWS",
    "THREAD_MERGE_MIN_WINDOWS",
    "LatencyRollup",
    "LatencySummaryMixin",
    "canonical_labels_hash",
]
