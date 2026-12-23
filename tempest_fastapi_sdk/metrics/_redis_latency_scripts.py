"""Lua scripts, buffer and reply parsing of :class:`RedisLatencyStore`.

Private to :mod:`tempest_fastapi_sdk.metrics.redis_latency`, split out so the
store module stays under the file-size ceiling.
"""

from __future__ import annotations

import bisect
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

from pydantic import JsonValue

from tempest_fastapi_sdk.metrics.latency import LatencyWindow, bucket_label

BUCKET_FIELD_PREFIX: Final[str] = "le:"
"""Prefix of the per-band fields of a window hash."""

ROLLED_FIELD_PREFIX: Final[str] = "rolled:"
"""Prefix of the fields that mark what a rollup consolidated."""

MEMBER_SEPARATOR: Final[str] = "|"
"""Separator of ``<window_start>|<labels_json>`` index members."""

FLUSH_LUA: Final[str] = """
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

GAUGE_LUA: Final[str] = """
local ttl = ARGV[3]
redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
redis.call('HSET', KEYS[2], ARGV[1], ARGV[4])
redis.call('EXPIRE', KEYS[1], ttl)
redis.call('EXPIRE', KEYS[2], ttl)
redis.call('SADD', KEYS[3], ARGV[5])
redis.call('EXPIRE', KEYS[3], ttl)
local removed = 0
if ARGV[6] ~= '' then
  local cutoff = tonumber(ARGV[6])
  local flat = redis.call('HGETALL', KEYS[2])
  for i = 1, #flat, 2 do
    if tonumber(flat[i + 1]) < cutoff then
      redis.call('HDEL', KEYS[1], flat[i])
      redis.call('HDEL', KEYS[2], flat[i])
      removed = removed + 1
    end
  end
end
if #KEYS >= 4 then
  redis.call('ZADD', KEYS[4], ARGV[4], ARGV[4] .. '|' .. ARGV[2])
  redis.call('ZREMRANGEBYSCORE', KEYS[4], '-inf', '(' .. ARGV[7])
  redis.call('ZREMRANGEBYRANK', KEYS[4], 0, -(tonumber(ARGV[8]) + 1))
  redis.call('EXPIRE', KEYS[4], ttl)
end
return removed
"""
"""Set one gauge value and its set time, and drop stale fields of the gauge.

``KEYS`` is the value hash, the set-time hash, the gauge key set and,
optionally, the series' history sorted set. ``ARGV`` is the labels JSON, the
value, the TTL, the set time (epoch), the gauge key, the stale cut-off
(epoch, ``""`` for none) and, with the history key, the history cut-off
(epoch) and the most samples kept. Every field whose set time is older than
the stale cut-off leaves both hashes; the script returns how many. The
history gets ``<set_at>|<value>`` scored by the set time, then loses what is
older than its cut-off and all but the newest samples.
"""

PURGE_GAUGE_LUA: Final[str] = """
local cutoff = tonumber(ARGV[1])
local flat = redis.call('HGETALL', KEYS[2])
local removed = 0
for i = 1, #flat, 2 do
  if tonumber(flat[i + 1]) < cutoff then
    redis.call('HDEL', KEYS[1], flat[i])
    redis.call('HDEL', KEYS[2], flat[i])
    removed = removed + 1
  end
end
return removed
"""
"""Drop the fields of one gauge set before ``ARGV[1]`` (epoch).

``KEYS`` is the value hash and the set-time hash. A field without a set time
(flushed by an SDK version that did not record one) is kept.
"""

GAUGE_HISTORY_READ_LUA: Final[str] = """
return redis.call('ZRANGEBYSCORE', KEYS[1], ARGV[1], '+inf')
"""
"""History samples of one series set at or after ``ARGV[1]`` (epoch), oldest first."""

GAUGE_READ_LUA: Final[str] = """
return {redis.call('HGET', KEYS[1], ARGV[1]), redis.call('HGET', KEYS[2], ARGV[1])}
"""
"""One gauge field and its set time: ``KEYS`` value hash, set-time hash."""

EXISTS_LUA: Final[str] = """
local out = {}
for i = 1, #KEYS do
  out[i] = redis.call('EXISTS', KEYS[i])
end
return out
"""
"""``1`` or ``0`` for each declared key, in ``KEYS`` order."""

MARK_LUA: Final[str] = """
local h = KEYS[1]
if redis.call('EXISTS', h) == 0 then
  return 0
end
local rolled = tonumber(redis.call('HGET', h, 'rolled:count') or '0')
if rolled ~= tonumber(ARGV[1]) then
  return 0
end
redis.call('HINCRBY', h, 'rolled:count', ARGV[2])
redis.call('HINCRBY', h, 'rolled:errors', ARGV[3])
redis.call('HINCRBYFLOAT', h, 'rolled:sum_ms', ARGV[4])
for i = 5, #ARGV, 2 do
  redis.call('HINCRBY', h, 'rolled:' .. ARGV[i], ARGV[i + 1])
end
return 1
"""
"""Mark what a rollup consolidated from one window, at most once.

``ARGV`` is the ``rolled:count`` the window had when it was read, then the
count, errors and sum consolidated, then ``field, count`` band pairs. The
marks add to the ``rolled:*`` fields only while ``rolled:count`` still holds
the value read, so replaying the same mark changes nothing; the script then
returns ``0``. A window already gone (expired) is left alone. The mark does
not refresh the TTL.
"""

RANGE_LUA: Final[str] = """
local offset = ARGV[4] or 0
return redis.call('ZRANGEBYSCORE', KEYS[1], ARGV[1], ARGV[2], 'LIMIT', offset, ARGV[3])
"""
"""Index members of one key between two window starts (inclusive).

``ARGV`` is the low and high score, the most members, and the offset
(``0`` when left out).
"""

HGETALL_LUA: Final[str] = """
local out = {}
for i = 1, #KEYS do
  out[i] = redis.call('HGETALL', KEYS[i])
end
return out
"""
"""Every field of each declared hash, in ``KEYS`` order."""

SMEMBERS_LUA: Final[str] = """
return redis.call('SMEMBERS', KEYS[1])
"""
"""The members of one set."""

HGET_LUA: Final[str] = """
return redis.call('HGET', KEYS[1], ARGV[1])
"""
"""One field of one hash."""

DELETE_LUA: Final[str] = """
local h = KEYS[1]
local read = tonumber(ARGV[3])
local current = tonumber(redis.call('HGET', h, 'count') or '0')
local rolled = tonumber(redis.call('HGET', h, 'rolled:count') or '0')
if current - rolled <= read then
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
than was read (beyond what a rollup marked as rolled up) it is deleted
(with its index member, and the key from the key set once its index is
empty) and the script returns ``1``. When a late flush
added observations after the read, only the read amounts are subtracted, the
remainder stays for the next read, and the script returns ``0``. ``min_ms``,
``max_ms`` and the exemplar stay as they were: they still bound the
remainder, and merging them again with what was already consolidated changes
nothing.
"""


@dataclass
class Accumulator:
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

    def merge(self, other: Accumulator) -> None:
        """Fold another aggregate of the same series and window in.

        Args:
            other (Accumulator): The aggregate to absorb.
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
                pairs.extend((BUCKET_FIELD_PREFIX + bucket_label(bound), str(value)))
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


SeriesKey = tuple[str, str, int]
"""``(key, labels_json, window_start)``: one buffered window."""


def labels_json(labels: Mapping[str, str] | None) -> str:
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


def text(value: object) -> str:
    """Decode a Redis reply element to ``str``.

    Args:
        value (object): ``bytes``, ``str`` or a number.

    Returns:
        str: The text.
    """
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def as_list(reply: object) -> list[object]:
    """Read a Redis array reply.

    Args:
        reply (object): The reply.

    Returns:
        list[object]: The elements; empty for a nil reply.
    """
    if isinstance(reply, list | tuple):
        return list(reply)
    return []


def as_fields(reply: object) -> dict[str, str]:
    """Read an ``HGETALL`` reply.

    Args:
        reply (object): Alternating field names and values.

    Returns:
        dict[str, str]: Field to value; empty for a missing hash.
    """
    flat = as_list(reply)
    return {text(flat[i]): text(flat[i + 1]) for i in range(0, len(flat) - 1, 2)}


def epoch(moment: datetime) -> float:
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


def member_of(window: LatencyWindow) -> str:
    """Return the index member of a window.

    Args:
        window (LatencyWindow): The window.

    Returns:
        str: ``<window_start>|<labels_json>``.
    """
    start = int(window.start.timestamp())
    return f"{start}{MEMBER_SEPARATOR}{labels_json(window.labels)}"


def band_pairs(buckets: Mapping[str, int]) -> list[str]:
    """Flatten per-band counts into the ``field, count`` pairs scripts take.

    Args:
        buckets (Mapping[str, int]): Counts keyed by band label.

    Returns:
        list[str]: ``le:<label>, <count>`` pairs.
    """
    pairs: list[str] = []
    for label, value in buckets.items():
        pairs.extend((BUCKET_FIELD_PREFIX + label, str(value)))
    return pairs


def parse_window(
    key: str,
    member: str,
    fields: Mapping[str, str],
    *,
    default_window_seconds: int,
    net_of_rolled: bool = False,
) -> tuple[LatencyWindow | None, int]:
    """Build a :class:`LatencyWindow` from the fields of a window hash.

    Args:
        key (str): The metric key.
        member (str): The index member.
        fields (Mapping[str, str]): The hash.
        default_window_seconds (int): Length when the hash lacks one.
        net_of_rolled (bool): Subtract what a rollup marked as rolled up
            (``rolled:*`` fields) from the count, errors, sum and bands.

    Returns:
        tuple[LatencyWindow | None, int]: The window (``None`` when it holds
        no observation, after the subtraction) and the ``rolled:count``
        mark.
    """
    rolled_count = int(fields.get(ROLLED_FIELD_PREFIX + "count", "0"))
    count = int(fields.get("count", "0"))
    errors = int(fields.get("errors", "0"))
    sum_ms = float(fields.get("sum_ms", "0"))
    buckets = {
        name[len(BUCKET_FIELD_PREFIX) :]: int(value)
        for name, value in fields.items()
        if name.startswith(BUCKET_FIELD_PREFIX)
    }
    if net_of_rolled:
        count -= rolled_count
        errors -= int(fields.get(ROLLED_FIELD_PREFIX + "errors", "0"))
        sum_ms -= float(fields.get(ROLLED_FIELD_PREFIX + "sum_ms", "0"))
        buckets = {
            label: value
            - int(fields.get(ROLLED_FIELD_PREFIX + BUCKET_FIELD_PREFIX + label, "0"))
            for label, value in buckets.items()
        }
    if count <= 0:
        return None, rolled_count
    start_text, _, labels_text = member.partition(MEMBER_SEPARATOR)
    raw_exemplar = fields.get("max_exemplar", "")
    exemplar: dict[str, JsonValue] | None = (
        json.loads(raw_exemplar) if raw_exemplar else None
    )
    window = LatencyWindow(
        key=key,
        labels=json.loads(labels_text or "{}"),
        start=datetime.fromtimestamp(int(start_text), tz=UTC),
        window_seconds=int(fields.get("window_seconds", default_window_seconds)),
        count=count,
        errors=errors,
        sum_ms=sum_ms,
        min_ms=float(fields.get("min_ms", "0")),
        max_ms=float(fields.get("max_ms", "0")),
        max_exemplar=exemplar,
        buckets={label: value for label, value in buckets.items() if value > 0},
    )
    return window, rolled_count
