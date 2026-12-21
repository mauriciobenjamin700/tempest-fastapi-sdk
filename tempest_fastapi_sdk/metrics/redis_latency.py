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

Every key carries the TTL, refreshed on each flush. The scripts touch only
the keys they declare, but a read spans several of them, so the store
targets a standalone Redis (or one cluster slot via a ``{hash tag}`` in
``prefix``).
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import itertools
import json
import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Protocol, runtime_checkable

from pydantic import JsonValue

from tempest_fastapi_sdk.metrics.latency import (
    DEFAULT_LATENCY_BUCKETS_MS,
    LatencyPoint,
    LatencySummary,
    LatencyWindow,
    bucket_label,
    labels_match,
    summarize_windows,
)
from tempest_fastapi_sdk.metrics.sink import SINK_LOGGER_NAME, MetricOutcomeEnum

_BUCKET_FIELD_PREFIX: Final[str] = "le:"
_MEMBER_SEPARATOR: Final[str] = "|"
_READ_CHUNK: Final[int] = 200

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


_FLUSH_LUA: Final[str] = """
local h = KEYS[1]
redis.call('HINCRBY', h, 'count', ARGV[5])
redis.call('HINCRBY', h, 'errors', ARGV[6])
redis.call('HINCRBYFLOAT', h, 'sum_ms', ARGV[7])
local cur_min = redis.call('HGET', h, 'min_ms')
if (not cur_min) or tonumber(ARGV[8]) < tonumber(cur_min) then
  redis.call('HSET', h, 'min_ms', ARGV[8])
end
local cur_max = redis.call('HGET', h, 'max_ms')
if (not cur_max) or tonumber(ARGV[9]) > tonumber(cur_max) then
  redis.call('HSET', h, 'max_ms', ARGV[9], 'max_exemplar', ARGV[10])
end
redis.call('HSETNX', h, 'window_seconds', ARGV[11])
for i = 12, #ARGV, 2 do
  redis.call('HINCRBY', h, ARGV[i], ARGV[i + 1])
end
local ttl = tonumber(ARGV[4])
redis.call('EXPIRE', h, ttl)
redis.call('ZADD', KEYS[2], ARGV[3], ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf',
  '(' .. (tonumber(ARGV[3]) - ttl - tonumber(ARGV[11])))
redis.call('EXPIRE', KEYS[2], ttl)
redis.call('SADD', KEYS[3], ARGV[1])
redis.call('EXPIRE', KEYS[3], ttl)
return 1
"""
"""Merge one buffered window into its hash, atomically.

``KEYS`` is the window hash, the key's index and the key set. ``ARGV`` is
the key, the index member, the window start, the TTL, count, errors, sum,
min, max, the max exemplar JSON (``""`` for none), the window length, then
``field, count`` pairs for the bands. Counts add (``HINCRBY``), the sum adds
(``HINCRBYFLOAT``), min and max are compare-and-set, and the exemplar moves
with the max. Index members older than the TTL are pruned.
"""

_GAUGE_LUA: Final[str] = """
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('EXPIRE', KEYS[1], ARGV[3])
return 1
"""
"""Set one gauge value: ``KEYS[1]`` hash, ``ARGV`` labels JSON, value, TTL."""

_RANGE_LUA: Final[str] = """
return redis.call('ZRANGEBYSCORE', KEYS[1], ARGV[1], ARGV[2], 'LIMIT', 0, ARGV[3])
"""
"""Index members of one key between two window starts (inclusive)."""

_HGETALL_LUA: Final[str] = """
local out = {}
for i = 1, #KEYS do
  out[i] = redis.call('HGETALL', KEYS[i])
end
return out
"""
"""Every field of each declared hash, in ``KEYS`` order."""

_SMEMBERS_LUA: Final[str] = """
return redis.call('SMEMBERS', KEYS[1])
"""
"""The members of one set."""

_HGET_LUA: Final[str] = """
return redis.call('HGET', KEYS[1], ARGV[1])
"""
"""One field of one hash."""

_DELETE_LUA: Final[str] = """
local h = KEYS[1]
local read = tonumber(ARGV[3])
local current = tonumber(redis.call('HGET', h, 'count') or '0')
if current <= read then
  redis.call('DEL', h)
  redis.call('ZREM', KEYS[2], ARGV[2])
  if redis.call('ZCARD', KEYS[2]) == 0 then
    redis.call('SREM', KEYS[3], ARGV[1])
  end
  return 1
end
redis.call('HINCRBY', h, 'count', -read)
redis.call('HINCRBY', h, 'errors', -tonumber(ARGV[4]))
redis.call('HINCRBYFLOAT', h, 'sum_ms', -tonumber(ARGV[5]))
for i = 6, #ARGV, 2 do
  redis.call('HINCRBY', h, ARGV[i], -tonumber(ARGV[i + 1]))
end
return 0
"""
"""Remove exactly what was read from one window, atomically.

``ARGV`` is the key, the index member, then the count, errors and sum that
were read, then ``field, count`` band pairs. When the hash holds no more
than was read it is deleted (with its index member, and the key from the key
set once its index is empty) and the script returns ``1``. When a late flush
added observations after the read, only the read amounts are subtracted, the
remainder stays for the next read, and the script returns ``0``. ``min_ms``,
``max_ms`` and the exemplar stay as they were: they still bound the
remainder, and merging them again with what was already consolidated changes
nothing.
"""


@dataclass
class _Accumulator:
    """In-memory aggregate of one ``(key, labels, window)`` before a flush.

    Attributes:
        bounds (tuple[float, ...]): Band upper bounds, without ``+Inf``.
        count (int): Observations.
        errors (int): Observations whose outcome was not ``"ok"``.
        sum_ms (float): Sum of the durations.
        min_ms (float): Smallest duration.
        max_ms (float): Largest duration.
        max_exemplar (dict[str, JsonValue] | None): Exemplar of the max.
        buckets (list[int]): Per-band counts; the last entry is ``+Inf``.
    """

    bounds: tuple[float, ...]
    count: int = 0
    errors: int = 0
    sum_ms: float = 0.0
    min_ms: float = math.inf
    max_ms: float = -math.inf
    max_exemplar: dict[str, JsonValue] | None = None
    buckets: list[int] = field(default_factory=list)

    def add(
        self,
        duration_ms: float,
        *,
        is_error: bool,
        exemplar: Mapping[str, JsonValue] | None,
    ) -> None:
        """Fold one observation in.

        Args:
            duration_ms (float): The duration.
            is_error (bool): Whether it counts as an error.
            exemplar (Mapping[str, JsonValue] | None): Its attributes.
        """
        if not self.buckets:
            self.buckets = [0] * (len(self.bounds) + 1)
        self.count += 1
        self.errors += int(is_error)
        self.sum_ms += duration_ms
        self.min_ms = min(self.min_ms, duration_ms)
        if duration_ms > self.max_ms:
            self.max_ms = duration_ms
            self.max_exemplar = dict(exemplar) if exemplar else None
        self.buckets[bisect.bisect_left(self.bounds, duration_ms)] += 1

    def merge(self, other: _Accumulator) -> None:
        """Fold another aggregate of the same series and window in.

        Args:
            other (_Accumulator): The aggregate to absorb.
        """
        if not self.buckets:
            self.buckets = [0] * (len(self.bounds) + 1)
        self.count += other.count
        self.errors += other.errors
        self.sum_ms += other.sum_ms
        self.min_ms = min(self.min_ms, other.min_ms)
        if other.max_ms > self.max_ms:
            self.max_ms = other.max_ms
            self.max_exemplar = other.max_exemplar
        for index, value in enumerate(other.buckets):
            self.buckets[index] += value

    def band_fields(self) -> list[str]:
        """Return the ``le:<bound>`` field and count of each non-empty band.

        Returns:
            list[str]: Flat ``field, count`` pairs, as the scripts take them.
        """
        pairs: list[str] = []
        bounds = (*self.bounds, math.inf)
        for bound, value in zip(bounds, self.buckets, strict=True):
            if value:
                pairs.extend((_BUCKET_FIELD_PREFIX + bucket_label(bound), str(value)))
        return pairs


_SeriesKey = tuple[str, str, int]


def _labels_json(labels: Mapping[str, str] | None) -> str:
    """Render labels canonically (sorted keys, compact) for a Redis member.

    Args:
        labels (Mapping[str, str] | None): The labels.

    Returns:
        str: The JSON object, ``"{}"`` when there is none.
    """
    return json.dumps(
        {str(name): str(value) for name, value in sorted((labels or {}).items())},
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _text(value: object) -> str:
    """Decode a Redis reply element to ``str``.

    Args:
        value (object): ``bytes``, ``str`` or a number.

    Returns:
        str: The text.
    """
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _as_list(reply: object) -> list[object]:
    """Read a Redis array reply.

    Args:
        reply (object): The reply.

    Returns:
        list[object]: The elements; empty for a nil reply.
    """
    if isinstance(reply, list | tuple):
        return list(reply)
    return []


def _epoch(moment: datetime) -> float:
    """Convert an aware datetime to epoch seconds.

    Args:
        moment (datetime): A timezone-aware datetime.

    Returns:
        float: Seconds since the epoch.

    Raises:
        ValueError: When ``moment`` is naive.
    """
    if moment.tzinfo is None:
        raise ValueError("start/end/before must be timezone-aware datetimes")
    return moment.timestamp()


class RedisLatencyStore:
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
        self._buffer: OrderedDict[_SeriesKey, _Accumulator] = OrderedDict()
        self._gauges: dict[tuple[str, str], float] = {}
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
        series: _SeriesKey = (key, _labels_json(labels), start)
        is_error = str(outcome) != MetricOutcomeEnum.OK.value
        with self._lock:
            accumulator = self._buffer.get(series)
            if accumulator is None:
                self._make_room()
                accumulator = _Accumulator(bounds=self.bounds_for(key))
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
                flush wins.
            labels (Mapping[str, str] | None): Low-cardinality dimensions.
        """
        with self._lock:
            self._gauges[(key, _labels_json(labels))] = float(value)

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
            for index, ((key, labels_json, start), accumulator) in enumerate(items):
                member = f"{start}{_MEMBER_SEPARATOR}{labels_json}"
                exemplar = (
                    json.dumps(accumulator.max_exemplar, default=str)
                    if accumulator.max_exemplar
                    else ""
                )
                try:
                    await self._redis.eval(
                        _FLUSH_LUA,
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
            for position, ((key, labels_json), value) in enumerate(gauge_items):
                try:
                    await self._redis.eval(
                        _GAUGE_LUA,
                        1,
                        f"{self.prefix}:gauge:{key}",
                        labels_json,
                        repr(value),
                        self.ttl_seconds,
                    )
                except Exception:
                    _logger.warning(
                        "RedisLatencyStore gauge flush failed.", exc_info=True
                    )
                    self._requeue([], dict(gauge_items[position:]))
                    break
            return written

    def _requeue(
        self,
        items: list[tuple[_SeriesKey, _Accumulator]],
        gauges: dict[tuple[str, str], float],
    ) -> None:
        """Put unsent windows and gauges back in front of newer data.

        Args:
            items (list[tuple[_SeriesKey, _Accumulator]]): Unsent windows,
                oldest first.
            gauges (dict[tuple[str, str], float]): Unsent gauge values.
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

    async def _members(self, key: str, low: str, high: str, limit: int) -> list[str]:
        """List index members of a key between two scores.

        Args:
            key (str): The metric key.
            low (str): Lowest window start (``ZRANGEBYSCORE`` syntax).
            high (str): Highest window start.
            limit (int): Most members returned.

        Returns:
            list[str]: ``<window_start>|<labels_json>`` members, oldest first.
        """
        reply = await self._redis.eval(
            _RANGE_LUA, 1, self._index_key(key), low, high, limit
        )
        return [_text(item) for item in _as_list(reply)]

    async def _read_windows(
        self, key: str, members: Sequence[str]
    ) -> list[LatencyWindow | None]:
        """Read the hashes of the given windows.

        Args:
            key (str): The metric key.
            members (Sequence[str]): Index members.

        Returns:
            list[LatencyWindow | None]: One entry per member; ``None`` when
            the hash expired or is empty.
        """
        out: list[LatencyWindow | None] = []
        for offset in range(0, len(members), _READ_CHUNK):
            chunk = members[offset : offset + _READ_CHUNK]
            keys = [self._window_key(key, member) for member in chunk]
            reply = await self._redis.eval(_HGETALL_LUA, len(keys), *keys)
            for member, flat in zip(chunk, _as_list(reply), strict=False):
                out.append(self._parse_window(key, member, _as_list(flat)))
        return out

    def _parse_window(
        self, key: str, member: str, flat: list[object]
    ) -> LatencyWindow | None:
        """Build a :class:`LatencyWindow` from an ``HGETALL`` reply.

        Args:
            key (str): The metric key.
            member (str): The index member.
            flat (list[object]): Alternating field names and values.

        Returns:
            LatencyWindow | None: The window, or ``None`` when empty.
        """
        fields = {
            _text(flat[i]): _text(flat[i + 1]) for i in range(0, len(flat) - 1, 2)
        }
        count = int(fields.get("count", "0"))
        if count <= 0:
            return None
        start_text, _, labels_json = member.partition(_MEMBER_SEPARATOR)
        raw_exemplar = fields.get("max_exemplar", "")
        exemplar: dict[str, JsonValue] | None = (
            json.loads(raw_exemplar) if raw_exemplar else None
        )
        buckets = {
            name[len(_BUCKET_FIELD_PREFIX) :]: int(value)
            for name, value in fields.items()
            if name.startswith(_BUCKET_FIELD_PREFIX) and int(value) > 0
        }
        return LatencyWindow(
            key=key,
            labels=json.loads(labels_json or "{}"),
            start=datetime.fromtimestamp(int(start_text), tz=UTC),
            window_seconds=int(fields.get("window_seconds", self.window_seconds)),
            count=count,
            errors=int(fields.get("errors", "0")),
            sum_ms=float(fields.get("sum_ms", "0")),
            min_ms=float(fields.get("min_ms", "0")),
            max_ms=float(fields.get("max_ms", "0")),
            max_exemplar=exemplar,
            buckets=buckets,
        )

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
        low = math.floor(_epoch(start) / self.window_seconds) * self.window_seconds
        high = _epoch(end)
        members = await self._members(key, str(low), f"({high!r}", 1_000_000)
        found = await self._read_windows(key, members)
        return [
            window
            for window in found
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

    async def gauge(
        self, key: str, *, labels: Mapping[str, str] | None = None
    ) -> float | None:
        """Read the last flushed value of a gauge.

        Args:
            key (str): The gauge name.
            labels (Mapping[str, str] | None): Its exact labels.

        Returns:
            float | None: The value, or ``None`` when never flushed (or
            expired).
        """
        reply = await self._redis.eval(
            _HGET_LUA, 1, f"{self.prefix}:gauge:{key}", _labels_json(labels)
        )
        if reply is None or reply is False:
            return None
        return float(_text(reply))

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
        list to drain more than ``limit``.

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
        if limit <= 0:
            raise ValueError("limit must be > 0")
        cutoff = (
            self._clock() - 2 * self.flush_interval_s
            if before is None
            else _epoch(before)
        )
        highest_start = cutoff - self.window_seconds
        keys_reply = await self._redis.eval(_SMEMBERS_LUA, 1, self._keys_key)
        out: list[LatencyWindow] = []
        for key in sorted(_text(item) for item in _as_list(keys_reply)):
            remaining = limit - len(out)
            if remaining <= 0:
                break
            members = await self._members(key, "-inf", repr(highest_start), remaining)
            for window in await self._read_windows(key, members):
                if window is not None:
                    out.append(window)
        return out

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
            start = int(window.start.timestamp())
            member = f"{start}{_MEMBER_SEPARATOR}{_labels_json(window.labels)}"
            bands: list[str] = []
            for label, value in window.buckets.items():
                bands.extend((_BUCKET_FIELD_PREFIX + label, str(value)))
            reply = await self._redis.eval(
                _DELETE_LUA,
                3,
                self._window_key(window.key, member),
                self._index_key(window.key),
                self._keys_key,
                window.key,
                member,
                window.count,
                window.errors,
                repr(window.sum_ms),
                *bands,
            )
            if isinstance(reply, int) and reply == 1:
                removed += 1
        return removed


__all__: list[str] = ["LatencyRedisClient", "RedisLatencyStore"]
