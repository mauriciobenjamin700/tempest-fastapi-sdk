"""A metric sink that aggregates latency histograms in Redis, across workers.

Every worker process buffers its measurements in memory and a background
task ships them to Redis every few seconds, one atomic Lua call per
``(key, labels, window)``. Workers writing to the same Redis therefore add
up into one histogram per window, readable with
:meth:`RedisLatencyStore.summarize` and :meth:`RedisLatencyStore.series`
without a Prometheus server.

Redis layout, under ``prefix``:

- ``<prefix>:w:<key>:<window_start>|<labels_json>`` — a hash per window
  and series: ``count``, ``errors``, ``sum_ms``, ``min_ms``, ``max_ms``,
  ``max_exemplar`` (JSON), ``window_seconds`` and one ``le:<bound>`` field
  per band.
- ``<prefix>:idx:<key>`` — a sorted set of ``<window_start>|<labels_json>``
  members scored by window start, to find a key's windows by time.
- ``<prefix>:keys`` — the set of keys that have windows.
- ``<prefix>:gauge:<key>`` — a hash of ``labels_json`` to the last gauge
  value.
- ``<prefix>:gauge_at:<key>`` — a hash of ``labels_json`` to the epoch at
  which that value was set.
- ``<prefix>:gauge_keys`` — the set of gauge keys.
- ``<prefix>:gauge_hist:<key>:<labels_json>`` — with ``gauge_history_s``,
  a sorted set of ``<set_at>|<value>`` members scored by the set time: the
  short history of one gauge series.

A window a :class:`~tempest_fastapi_sdk.metrics.LatencyRollup` consolidated
with ``keep_windows=True`` also carries ``rolled:*`` fields: how much of it
was already rolled up (see :meth:`RedisLatencyStore.mark_rolled`).

Every key carries the TTL, refreshed on each flush. The scripts touch only
the keys they declare, but a read spans several of them, so the store
targets a standalone Redis (or one cluster slot via a ``{hash tag}`` in
``prefix``).
"""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Protocol, runtime_checkable

from pydantic import JsonValue

from tempest_fastapi_sdk.metrics._redis_latency_gauges import GaugeReadsMixin
from tempest_fastapi_sdk.metrics._redis_latency_scripts import (
    DELETE_LUA,
    FLUSH_LUA,
    GAUGE_LUA,
    HGETALL_LUA,
    MARK_LUA,
    MEMBER_SEPARATOR,
    RANGE_LUA,
    SMEMBERS_LUA,
    Accumulator,
    SeriesKey,
    as_fields,
    as_list,
    band_pairs,
    epoch,
    labels_json,
    member_of,
    parse_window,
    text,
)
from tempest_fastapi_sdk.metrics.latency import (
    DEFAULT_LATENCY_BUCKETS_MS,
    LatencyPoint,
    LatencySummary,
    LatencyWindow,
    UnrolledWindow,
    labels_match,
    summarize_windows,
)
from tempest_fastapi_sdk.metrics.sink import SINK_LOGGER_NAME, MetricOutcomeEnum

_READ_CHUNK: Final[int] = 200

DEFAULT_GAUGE_HISTORY_MAX_SAMPLES: Final[int] = 720
"""Most history samples per gauge series: an hour at the 5 s flush interval."""

_logger: logging.Logger = logging.getLogger(SINK_LOGGER_NAME)


@runtime_checkable
class LatencyRedisClient(Protocol):
    """Minimal async Redis surface used by :class:`RedisLatencyStore`.

    Matches ``redis.asyncio.Redis`` (and ``fakeredis.FakeAsyncRedis``): the
    store does everything through Lua scripts, so ``eval`` is the only
    member.
    """

    def eval(
        self,
        script: str,
        numkeys: int,
        /,
        *keys_and_args: Any,
    ) -> Awaitable[object]:
        """Evaluate a Lua ``script`` server-side.

        Args:
            script (str): The Lua source to evaluate.
            numkeys (int): How many of ``keys_and_args`` are keys.
            *keys_and_args (Any): The keys, then the arguments.

        Returns:
            Awaitable[object]: Resolves to the script's reply (integers,
            ``bytes``/``str`` and nested lists), parsed by the store.
        """
        ...


class RedisLatencyStore(GaugeReadsMixin):
    """Latency histograms per window, shared by every worker through Redis.

    Implements :class:`~tempest_fastapi_sdk.metrics.MetricSink`.
    :meth:`record` and :meth:`set_gauge` only update an in-memory buffer
    (no I/O, safe from any thread); :meth:`flush` ships the buffer, one
    atomic Lua call per ``(key, labels, window)``, and :meth:`start` runs it
    every ``flush_interval_s`` seconds until :meth:`stop`, which flushes one
    last time.

    Windows are aligned to the epoch (``start = floor(t / window_seconds) *
    window_seconds``) using the recording process's clock at the moment of
    :meth:`record`, so workers on hosts with skewed clocks can file the same
    request under neighbouring windows.

    A flush that fails is logged on the ``tempest.metrics`` logger and the
    unsent windows go back into the buffer for the next flush. The buffer
    holds at most ``max_buffered_series`` windows; past that, the oldest is
    dropped (and counted in :attr:`dropped_series`). A Redis error that
    happens after the script ran (a timeout on the reply) can count that one
    window twice when it is retried.

    Attributes:
        prefix (str): Prefix of every Redis key.
        window_seconds (int): Window length.
        flush_interval_s (float): Seconds between background flushes.
        ttl_seconds (int): TTL of every Redis key, refreshed on each flush.
        dropped_series (int): Windows dropped because the buffer was full.
        gauge_stale_after_s (float | None): Age after which a gauge series
            counts as stale.
        gauge_history_s (float | None): Seconds of history kept per gauge
            series; ``None`` keeps none.
        gauge_history_max_samples (int): Most history samples per series.
    """

    def __init__(
        self,
        redis: LatencyRedisClient,
        *,
        prefix: str = "latency",
        window_seconds: int = 60,
        flush_interval_s: float = 5.0,
        buckets_ms: Mapping[str, Sequence[float]] | None = None,
        default_buckets_ms: Sequence[float] = DEFAULT_LATENCY_BUCKETS_MS,
        ttl_seconds: int = 3600,
        max_buffered_series: int = 10_000,
        clock: Callable[[], float] = time.time,
        gauge_stale_after_s: float | None = None,
        gauge_history_s: float | None = None,
        gauge_history_max_samples: int = DEFAULT_GAUGE_HISTORY_MAX_SAMPLES,
    ) -> None:
        """Configure the store.

        Args:
            redis (LatencyRedisClient): Async Redis client
                (``redis.asyncio.Redis``).
            prefix (str): Prefix of every Redis key.
            window_seconds (int): Window length in seconds.
            flush_interval_s (float): Seconds between background flushes.
            buckets_ms (Mapping[str, Sequence[float]] | None): Band upper
                bounds in milliseconds by full key (``"http.request"``) or by
                family (the part before the first dot: ``"http"``). A full
                key wins over its family. Put the highest bound above the
                operation's timeout, so the p99 does not land in the open
                ``+Inf`` band.
            default_buckets_ms (Sequence[float]): Bounds for keys matched by
                neither.
            ttl_seconds (int): TTL of every Redis key. Keep it above the
                interval at which you read or consolidate windows.
            max_buffered_series (int): Most windows the in-memory buffer
                holds between flushes.
            clock (Callable[[], float]): Epoch seconds; tests inject one.
            gauge_stale_after_s (float | None): Seconds after which a gauge
                series without a new value counts as stale: :meth:`gauge` and
                :meth:`gauges` leave it out, and every gauge flush removes the
                stale series of the gauges it writes. Set it when a label
                turns over (a ``pid`` changes on every restart); ``None``
                keeps every series until the hash's TTL.
            gauge_history_s (float | None): Seconds of history kept per
                gauge series, read with :meth:`gauge_history`: every flush
                also stores the flushed value with its set time, in the same
                Lua call, and drops the samples older than this. A series
                gets at most one sample per flush (the last value set before
                it). ``None`` keeps only the current value, as before.
            gauge_history_max_samples (int): Most samples kept per series,
                newest first, whatever their age.

        Raises:
            ValueError: When a duration or size is not positive, or a set of
                bounds is empty, not strictly increasing, or not positive.
        """
        if window_seconds <= 0 or flush_interval_s <= 0 or ttl_seconds <= 0:
            raise ValueError(
                "window_seconds, flush_interval_s and ttl_seconds must be > 0"
            )
        if max_buffered_series <= 0:
            raise ValueError("max_buffered_series must be > 0")
        if gauge_stale_after_s is not None and gauge_stale_after_s <= 0:
            raise ValueError("gauge_stale_after_s must be > 0")
        if gauge_history_s is not None and gauge_history_s <= 0:
            raise ValueError("gauge_history_s must be > 0")
        if gauge_history_max_samples <= 0:
            raise ValueError("gauge_history_max_samples must be > 0")
        self._redis: LatencyRedisClient = redis
        self.prefix: str = prefix
        self.window_seconds: int = int(window_seconds)
        self.flush_interval_s: float = float(flush_interval_s)
        self.ttl_seconds: int = int(ttl_seconds)
        self._max_buffered: int = max_buffered_series
        self._clock: Callable[[], float] = clock
        self._default_bounds: tuple[float, ...] = self._validate_bounds(
            default_buckets_ms
        )
        self._bounds: dict[str, tuple[float, ...]] = {
            name: self._validate_bounds(bounds)
            for name, bounds in (buckets_ms or {}).items()
        }
        self._lock: threading.Lock = threading.Lock()
        self._buffer: OrderedDict[SeriesKey, Accumulator] = OrderedDict()
        self._gauges: dict[tuple[str, str], tuple[float, float]] = {}
        self.gauge_stale_after_s: float | None = (
            None if gauge_stale_after_s is None else float(gauge_stale_after_s)
        )
        self.gauge_history_s: float | None = (
            None if gauge_history_s is None else float(gauge_history_s)
        )
        self.gauge_history_max_samples: int = int(gauge_history_max_samples)
        self._task: asyncio.Task[None] | None = None
        self._flush_lock: asyncio.Lock = asyncio.Lock()
        self.dropped_series: int = 0

    @staticmethod
    def _validate_bounds(bounds: Sequence[float]) -> tuple[float, ...]:
        """Check one set of band bounds.

        Args:
            bounds (Sequence[float]): Upper bounds in milliseconds.

        Returns:
            tuple[float, ...]: The bounds as floats.

        Raises:
            ValueError: When empty, not strictly increasing, not positive,
                or infinite.
        """
        values = tuple(float(bound) for bound in bounds)
        if not values:
            raise ValueError("a set of latency buckets cannot be empty")
        if any(value <= 0 or math.isinf(value) for value in values):
            raise ValueError("latency bucket bounds must be positive and finite")
        if any(later <= earlier for earlier, later in itertools.pairwise(values)):
            raise ValueError("latency bucket bounds must be strictly increasing")
        return values

    def bounds_for(self, key: str) -> tuple[float, ...]:
        """Return the band bounds a key is recorded with.

        Args:
            key (str): The metric key.

        Returns:
            tuple[float, ...]: The bounds for the full key, else for its
            family, else the default (without the implicit ``+Inf``).
        """
        if key in self._bounds:
            return self._bounds[key]
        return self._bounds.get(key.split(".", 1)[0], self._default_bounds)

    def record(
        self,
        key: str,
        duration_ms: float,
        /,
        *,
        outcome: str = "ok",
        labels: Mapping[str, str] | None = None,
        exemplar: Mapping[str, JsonValue] | None = None,
    ) -> None:
        """Buffer one duration in its current window. No I/O.

        Args:
            key (str): What was measured (``"http.request"``).
            duration_ms (float): Wall-clock duration in milliseconds.
            outcome (str): How it ended; anything but ``"ok"`` counts in
                ``errors``.
            labels (Mapping[str, str] | None): Low-cardinality dimensions.
            exemplar (Mapping[str, JsonValue] | None): Attributes kept when
                this observation is the window's maximum.
        """
        start = int(self._clock() // self.window_seconds) * self.window_seconds
        series: SeriesKey = (key, labels_json(labels), start)
        is_error = str(outcome) != MetricOutcomeEnum.OK.value
        with self._lock:
            accumulator = self._buffer.get(series)
            if accumulator is None:
                self._make_room()
                accumulator = Accumulator(bounds=self.bounds_for(key))
                self._buffer[series] = accumulator
            accumulator.add(float(duration_ms), is_error=is_error, exemplar=exemplar)

    def set_gauge(
        self,
        key: str,
        value: float,
        /,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        """Buffer the current value of a gauge. No I/O.

        Args:
            key (str): The gauge name.
            value (float): Its current value; the last one set before a
                flush wins, with the moment it was set.
            labels (Mapping[str, str] | None): Low-cardinality dimensions.
        """
        with self._lock:
            self._gauges[(key, labels_json(labels))] = (float(value), self._clock())

    def _make_room(self) -> None:
        """Drop the oldest buffered windows until one more fits. Hold the lock."""
        while len(self._buffer) >= self._max_buffered:
            self._buffer.popitem(last=False)
            self.dropped_series += 1

    def _window_key(self, key: str, member: str) -> str:
        """Return the hash key of one window of one series.

        Args:
            key (str): The metric key.
            member (str): ``<window_start>|<labels_json>``.

        Returns:
            str: The Redis key.
        """
        return f"{self.prefix}:w:{key}:{member}"

    def _index_key(self, key: str) -> str:
        """Return the window index of one key.

        Args:
            key (str): The metric key.

        Returns:
            str: The Redis key of the sorted set.
        """
        return f"{self.prefix}:idx:{key}"

    @property
    def _keys_key(self) -> str:
        """The Redis set of keys that have windows."""
        return f"{self.prefix}:keys"

    async def flush(self) -> int:
        """Ship the buffer to Redis now.

        Concurrent calls run one after the other. On a Redis error the
        flush stops, the windows not yet sent return to the buffer, and the
        error is logged (never raised).

        Returns:
            int: Windows written.
        """
        async with self._flush_lock:
            with self._lock:
                pending = self._buffer
                self._buffer = OrderedDict()
                gauges = self._gauges
                self._gauges = {}
            written = 0
            items = list(pending.items())
            for index, ((key, labels_text, start), accumulator) in enumerate(items):
                member = f"{start}{MEMBER_SEPARATOR}{labels_text}"
                exemplar = (
                    json.dumps(accumulator.max_exemplar, default=str)
                    if accumulator.max_exemplar
                    else ""
                )
                try:
                    await self._redis.eval(
                        FLUSH_LUA,
                        3,
                        self._window_key(key, member),
                        self._index_key(key),
                        self._keys_key,
                        key,
                        member,
                        start,
                        self.ttl_seconds,
                        accumulator.count,
                        accumulator.errors,
                        repr(accumulator.sum_ms),
                        repr(accumulator.min_ms),
                        repr(accumulator.max_ms),
                        exemplar,
                        self.window_seconds,
                        *accumulator.band_fields(),
                    )
                except Exception:
                    _logger.warning(
                        "RedisLatencyStore flush failed; %d window(s) kept for the "
                        "next flush.",
                        len(items) - index,
                        exc_info=True,
                    )
                    self._requeue(items[index:], gauges)
                    return written
                written += 1
            gauge_items = list(gauges.items())
            cutoff = self._stale_cutoff(None)
            history_s = self.gauge_history_s
            for position, ((key, labels_text), (value, set_at)) in enumerate(
                gauge_items
            ):
                keys: list[str] = [
                    *self._gauge_keys(key),
                    f"{self.prefix}:gauge_keys",
                ]
                args: list[str | int] = [
                    labels_text,
                    repr(value),
                    self.ttl_seconds,
                    repr(set_at),
                    key,
                    "" if cutoff is None else repr(cutoff),
                ]
                if history_s is not None:
                    keys.append(self._gauge_history_key(key, labels_text))
                    args.extend(
                        (
                            repr(self._clock() - history_s),
                            self.gauge_history_max_samples,
                        )
                    )
                try:
                    await self._redis.eval(GAUGE_LUA, len(keys), *keys, *args)
                except Exception:
                    _logger.warning(
                        "RedisLatencyStore gauge flush failed.", exc_info=True
                    )
                    self._requeue([], dict(gauge_items[position:]))
                    break
            return written

    def _requeue(
        self,
        items: list[tuple[SeriesKey, Accumulator]],
        gauges: dict[tuple[str, str], tuple[float, float]],
    ) -> None:
        """Put unsent windows and gauges back in front of newer data.

        Args:
            items (list[tuple[SeriesKey, Accumulator]]): Unsent windows,
                oldest first.
            gauges (dict[tuple[str, str], tuple[float, float]]): Unsent gauge
                values with the moment each was set.
        """
        with self._lock:
            newer = self._buffer
            self._buffer = OrderedDict()
            for series, accumulator in [*items, *newer.items()]:
                existing = self._buffer.get(series)
                if existing is not None:
                    existing.merge(accumulator)
                    continue
                self._make_room()
                self._buffer[series] = accumulator
            for gauge_key, value in gauges.items():
                self._gauges.setdefault(gauge_key, value)

    def start(self) -> None:
        """Start the background flush loop. Idempotent; needs a running loop."""
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        """Flush every ``flush_interval_s`` until cancelled."""
        while True:
            await asyncio.sleep(self.flush_interval_s)
            await self.flush()

    async def stop(self) -> None:
        """Stop the loop and flush what is buffered. Idempotent."""
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.flush()

    async def _members(
        self, key: str, low: str, high: str, limit: int, offset: int = 0
    ) -> list[str]:
        """List index members of a key between two scores.

        Args:
            key (str): The metric key.
            low (str): Lowest window start (``ZRANGEBYSCORE`` syntax).
            high (str): Highest window start.
            limit (int): Most members returned.
            offset (int): Members skipped first.

        Returns:
            list[str]: ``<window_start>|<labels_json>`` members, oldest first.
        """
        reply = await self._redis.eval(
            RANGE_LUA, 1, self._index_key(key), low, high, limit, offset
        )
        return [text(item) for item in as_list(reply)]

    async def _read_windows(
        self, key: str, members: Sequence[str], *, net_of_rolled: bool = False
    ) -> list[tuple[LatencyWindow | None, int]]:
        """Read the hashes of the given windows.

        Args:
            key (str): The metric key.
            members (Sequence[str]): Index members.
            net_of_rolled (bool): Leave out what a rollup marked as rolled up.

        Returns:
            list[tuple[LatencyWindow | None, int]]: One entry per member: the
            window (``None`` when the hash expired or holds nothing) and its
            ``rolled:count`` mark.
        """
        out: list[tuple[LatencyWindow | None, int]] = []
        for offset in range(0, len(members), _READ_CHUNK):
            chunk = members[offset : offset + _READ_CHUNK]
            keys = [self._window_key(key, member) for member in chunk]
            reply = await self._redis.eval(HGETALL_LUA, len(keys), *keys)
            for member, flat in zip(chunk, as_list(reply), strict=False):
                out.append(
                    parse_window(
                        key,
                        member,
                        as_fields(flat),
                        default_window_seconds=self.window_seconds,
                        net_of_rolled=net_of_rolled,
                    )
                )
        return out

    async def windows(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> list[LatencyWindow]:
        """List the flushed windows of a key that start in ``[start, end)``.

        The window containing ``start`` is included. Only flushed data is
        visible: call :meth:`flush` first to include this process's buffer.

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
        low = math.floor(epoch(start) / self.window_seconds) * self.window_seconds
        high = epoch(end)
        members = await self._members(key, str(low), f"({high!r}", 1_000_000)
        found = await self._read_windows(key, members)
        return [
            window
            for window, _ in found
            if window is not None and labels_match(window.labels, labels)
        ]

    async def summarize(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> LatencySummary:
        """Merge every matching window in a time range into one summary.

        Args:
            key (str): The metric key.
            start (datetime): Range start, timezone-aware.
            end (datetime): Range end (exclusive), timezone-aware.
            labels (Mapping[str, str] | None): Pairs every series must carry;
                ``None`` merges every series of the key.

        Returns:
            LatencySummary: Count, errors, min, p50, p95, p99, max and the
            exemplar of the max; percentiles are estimated from the merged
            histogram (see
            :func:`~tempest_fastapi_sdk.metrics.estimate_percentile`).

        Raises:
            ValueError: When ``start`` or ``end`` is naive.
        """
        return summarize_windows(
            await self.windows(key, start=start, end=end, labels=labels)
        )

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
            step_seconds (int | None): Step length; ``None`` uses
                ``window_seconds``. Windows are grouped by the
                epoch-aligned step their start falls in.

        Returns:
            list[LatencyPoint]: One point per step that has data, oldest
            first; steps without data are left out.

        Raises:
            ValueError: When ``step_seconds`` is not positive, or ``start``
                or ``end`` is naive.
        """
        step = self.window_seconds if step_seconds is None else int(step_seconds)
        if step <= 0:
            raise ValueError("step_seconds must be > 0")
        grouped: dict[int, list[LatencyWindow]] = {}
        for window in await self.windows(key, start=start, end=end, labels=labels):
            bucket = int(window.start.timestamp() // step) * step
            grouped.setdefault(bucket, []).append(window)
        return [
            LatencyPoint(
                start=datetime.fromtimestamp(bucket, tz=UTC),
                summary=summarize_windows(grouped[bucket]),
            )
            for bucket in sorted(grouped)
        ]

    async def keys(self, prefix: str = "") -> list[str]:
        """List the keys that have flushed windows, by prefix.

        For a page that lists what exists (every ``dep.*`` dependency, every
        ``tasks.<name>`` job) without knowing the names. A key leaves the
        list when :meth:`delete_windows` removes its last window, or once
        its windows expire.

        Args:
            prefix (str): Plain-text prefix every key must start with
                (``"tasks."``); ``""`` lists all.

        Returns:
            list[str]: The keys, sorted; empty when none matches.
        """
        live = await self._live_keys(self._keys_key, self._index_key)
        return [key for key in live if key.startswith(prefix)]

    async def _closed(
        self, before: datetime | None, limit: int
    ) -> list[UnrolledWindow]:
        """Read the closed windows of every key, net of what was rolled up.

        Args:
            before (datetime | None): Cut-off, see :meth:`closed_windows`.
            limit (int): Most windows returned.

        Returns:
            list[UnrolledWindow]: Windows with something not rolled up yet.

        Raises:
            ValueError: When ``before`` is naive or ``limit`` not positive.
        """
        if limit <= 0:
            raise ValueError("limit must be > 0")
        cutoff = (
            self._clock() - 2 * self.flush_interval_s
            if before is None
            else epoch(before)
        )
        highest = repr(cutoff - self.window_seconds)
        keys_reply = await self._redis.eval(SMEMBERS_LUA, 1, self._keys_key)
        out: list[UnrolledWindow] = []
        for key in sorted(text(item) for item in as_list(keys_reply)):
            offset = 0
            while len(out) < limit:
                page = max(limit - len(out), _READ_CHUNK)
                members = await self._members(key, "-inf", highest, page, offset)
                if not members:
                    break
                offset += len(members)
                for window, rolled in await self._read_windows(
                    key, members, net_of_rolled=True
                ):
                    if window is not None and len(out) < limit:
                        out.append(UnrolledWindow(window=window, rolled_count=rolled))
                if len(members) < page:
                    break
            if len(out) >= limit:
                break
        return out

    async def closed_windows(
        self,
        *,
        before: datetime | None = None,
        limit: int = 1000,
    ) -> list[LatencyWindow]:
        """List flushed windows of every key that ended at or before ``before``.

        Meant for a job that consolidates windows elsewhere (a database
        table) and then calls :meth:`delete_windows` with the same objects
        once its write committed. Call it again until it returns an empty
        list to drain more than ``limit``. What :meth:`mark_rolled` marked as
        rolled up is left out of each window, and a window rolled up entirely
        is skipped.

        Args:
            before (datetime | None): Cut-off, timezone-aware. ``None`` uses
                now minus twice ``flush_interval_s``, so every worker's
                buffer for those windows has been flushed.
            limit (int): Most windows returned.

        Returns:
            list[LatencyWindow]: Oldest first within each key; empty when
            nothing is closed.

        Raises:
            ValueError: When ``before`` is naive or ``limit`` not positive.
        """
        return [item.window for item in await self._closed(before, limit)]

    async def unrolled_windows(
        self,
        *,
        before: datetime | None = None,
        limit: int = 1000,
    ) -> list[UnrolledWindow]:
        """List closed windows to roll up while keeping them readable here.

        Same selection as :meth:`closed_windows`, for a consolidation that
        leaves the windows in Redis (pages over the recent hours still read
        them) and calls :meth:`mark_rolled` instead of :meth:`delete_windows`
        once its write committed. Observations flushed into a window after
        it was marked come back on the next call, net of the mark. Each call
        reads every closed window still in Redis, marked or not, so it costs
        in proportion to the store's TTL.

        Args:
            before (datetime | None): Cut-off, as in :meth:`closed_windows`.
            limit (int): Most windows returned.

        Returns:
            list[UnrolledWindow]: The part of each window not rolled up yet,
            with the mark it was read against; empty when nothing is left.

        Raises:
            ValueError: When ``before`` is naive or ``limit`` not positive.
        """
        return await self._closed(before, limit)

    async def mark_rolled(self, items: Iterable[UnrolledWindow]) -> int:
        """Mark windows from :meth:`unrolled_windows` as rolled up.

        Adds each window's amounts to its ``rolled:*`` fields, only while
        the window still carries the ``rolled_count`` it was read with: a
        replay after a crash (the mark landed, the caller did not record it)
        changes nothing. The windows stay readable through :meth:`windows`
        and leave Redis by the TTL.

        Args:
            items (Iterable[UnrolledWindow]): Windows as read.

        Returns:
            int: Windows marked now (a replayed or expired one is not
            counted).
        """
        marked = 0
        for item in items:
            window = item.window
            reply = await self._redis.eval(
                MARK_LUA,
                1,
                self._window_key(window.key, member_of(window)),
                item.rolled_count,
                window.count,
                window.errors,
                repr(window.sum_ms),
                *band_pairs(window.buckets),
            )
            if isinstance(reply, int) and reply == 1:
                marked += 1
        return marked

    async def delete_windows(self, windows: Iterable[LatencyWindow]) -> int:
        """Remove windows returned by :meth:`closed_windows` (or :meth:`windows`).

        Removes exactly what each object holds: when a late flush added
        observations to a window after it was read, only the read amounts
        are subtracted and the remainder stays for the next read, so nothing
        is lost or counted twice. Call it once per read: repeating it for a
        window that is already gone is harmless, but repeating it for a
        window that kept a remainder subtracts the read amounts again.

        Args:
            windows (Iterable[LatencyWindow]): Windows as read.

        Returns:
            int: Windows removed entirely (a window that kept a remainder is
            not counted).
        """
        removed = 0
        for window in windows:
            member = member_of(window)
            reply = await self._redis.eval(
                DELETE_LUA,
                3,
                self._window_key(window.key, member),
                self._index_key(window.key),
                self._keys_key,
                window.key,
                member,
                window.count,
                window.errors,
                repr(window.sum_ms),
                *band_pairs(window.buckets),
            )
            if isinstance(reply, int) and reply == 1:
                removed += 1
        return removed


__all__: list[str] = [
    "DEFAULT_GAUGE_HISTORY_MAX_SAMPLES",
    "LatencyRedisClient",
    "RedisLatencyStore",
]
