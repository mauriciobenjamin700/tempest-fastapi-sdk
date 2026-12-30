"""In-memory Redis fake for :class:`~tempest_fastapi_sdk.metrics.ProductMetrics`.

Implements the six Lua scripts ``ProductMetrics`` executes through
``client.eval(script, numkeys, *keys_and_args)``, matching the exact script
constants from :mod:`tempest_common.metrics.product` so any drift fails
immediately instead of silently diverging.

HyperLogLog keys are stored as Python ``set[str]`` instances, so unique and
funnel counts are exact rather than approximate.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable
from datetime import date
from typing import Any, Literal

from tempest_common.metrics.product import (
    _BATCH_LUA,
    _COUNT_LUA,
    _READ_COUNTS_LUA,
    _READ_UNIQUES_LUA,
    _UNION_LUA,
    _UNIQUE_LUA,
)

ProductMetricKind = Literal["count", "unique", "step"]
"""Key kind written by :class:`~tempest_fastapi_sdk.metrics.ProductMetrics`."""

ProductMetricSetKind = Literal["unique", "step"]
"""Set-backed key kinds recorded by ``unique()`` and ``journey()``."""


def _text(value: object) -> str:
    """Decode a Redis key or argument to ``str``.

    Args:
        value (object): Raw key or argument passed to ``eval``.

    Returns:
        str: Decoded UTF-8 string representation.
    """
    if isinstance(value, bytes):
        return value.decode("utf-8")
    return str(value)


def _metric_key(prefix: str, kind: ProductMetricKind, name: str, day: date) -> str:
    """Build the Redis key used by ``ProductMetrics`` for a single day.

    Args:
        prefix (str): Key prefix configured on ``ProductMetrics``.
        kind (ProductMetricKind): Metric kind (``"count"``, ``"unique"``, or
            ``"step"``).
        name (str): Metric or funnel step name.
        day (date): Calendar day for the key.

    Returns:
        str: Formatted Redis key ``{prefix}:{kind}:{name}:{YYYY-MM-DD}``.
    """
    return f"{prefix}:{kind}:{name}:{day.isoformat()}"


class FakeProductMetricsRedis:
    """In-memory Redis stand-in implementing the ``ProductMetrics`` Lua scripts.

    Satisfies :class:`~tempest_fastapi_sdk.metrics.LatencyRedisClient` without
    requiring ``fakeredis[lua]`` or ``lupa``. Unique visitors and funnel steps
    are backed by ``set[str]`` rather than HyperLogLog, so cardinalities are
    exact.

    Example:

        >>> from tempest_fastapi_sdk.metrics import ProductMetrics
        >>> from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis
        >>> redis = FakeProductMetricsRedis()
        >>> metrics = ProductMetrics(redis, prefix="app:metrics")
    """

    def __init__(self) -> None:
        """Initialize empty counter, set, and expiration maps."""
        self._counts: dict[str, int] = {}
        self._sets: dict[str, set[str]] = {}
        self._expires: dict[str, int] = {}

    def eval(
        self,
        script: str,
        numkeys: int,
        /,
        *keys_and_args: Any,
    ) -> Awaitable[object]:
        """Execute one of the five ``ProductMetrics`` Lua scripts.

        Matches :meth:`~tempest_fastapi_sdk.metrics.LatencyRedisClient.eval`
        signature (returning an ``Awaitable[object]``) so both mypy and
        basedpyright accept this fake wherever a real Redis client is expected.

        Args:
            script (str): Lua script source emitted by ``ProductMetrics``.
            numkeys (int): Number of leading entries in ``keys_and_args`` that
                are Redis keys.
            *keys_and_args (Any): Keys followed by script arguments.

        Returns:
            Awaitable[object]: Coroutine resolving to the script reply.
        """
        return self._eval(script, numkeys, *keys_and_args)

    async def _eval(
        self,
        script: str,
        numkeys: int,
        *keys_and_args: Any,
    ) -> object:
        """Evaluate the recognized Lua script against in-memory state.

        Args:
            script (str): Lua script source emitted by ``ProductMetrics``.
            numkeys (int): Number of keys at the start of ``keys_and_args``.
            *keys_and_args (Any): Keys followed by script arguments.

        Returns:
            object: Script return value matching Redis semantics.

        Raises:
            ValueError: When ``numkeys`` is out of bounds, the script arguments
                are invalid, or ``script`` is not one of the five
                ``ProductMetrics`` scripts.
        """
        if numkeys < 0 or numkeys > len(keys_and_args):
            raise ValueError(
                f"invalid numkeys={numkeys} for {len(keys_and_args)} arguments"
            )
        keys: list[str] = [_text(item) for item in keys_and_args[:numkeys]]
        args: tuple[Any, ...] = keys_and_args[numkeys:]

        if script == _COUNT_LUA:
            if len(keys) != 1 or len(args) != 2:
                raise ValueError("_COUNT_LUA expects 1 key and 2 arguments")
            key = keys[0]
            expires_at = int(args[0])
            amount = int(args[1])
            self._prune(key)
            self._counts[key] = self._counts.get(key, 0) + amount
            self._set_expiry(key, expires_at)
            return 1

        if script == _UNIQUE_LUA:
            if len(keys) != 1 or len(args) != 2:
                raise ValueError("_UNIQUE_LUA expects 1 key and 2 arguments")
            key = keys[0]
            expires_at = int(args[0])
            member = _text(args[1])
            self._prune(key)
            self._sets.setdefault(key, set()).add(member)
            self._set_expiry(key, expires_at)
            return 1

        if script == _READ_COUNTS_LUA:
            for key in keys:
                self._prune(key)
            return [str(self._counts.get(key, 0)) for key in keys]

        if script == _READ_UNIQUES_LUA:
            for key in keys:
                self._prune(key)
            per_day: list[int] = [len(self._sets.get(key, ())) for key in keys]
            union: set[str] = set()
            for key in keys:
                union.update(self._sets.get(key, ()))
            per_day.append(len(union))
            return per_day

        if script == _UNION_LUA:
            union = set()
            for key in keys:
                self._prune(key)
                union.update(self._sets.get(key, ()))
            return len(union)

        if script == _BATCH_LUA:
            if len(args) != len(keys) * 3:
                raise ValueError("_BATCH_LUA expects 3 arguments per key")
            for idx, key in enumerate(keys):
                base = idx * 3
                kind = _text(args[base])
                expires_at = int(args[base + 1])
                raw_value = args[base + 2]
                self._prune(key)
                if kind == "count":
                    self._counts[key] = self._counts.get(key, 0) + int(raw_value)
                else:
                    self._sets.setdefault(key, set()).add(_text(raw_value))
                self._set_expiry(key, expires_at)
            return len(keys)

        raise ValueError(f"unsupported ProductMetrics Lua script: {script!r}")

    def _prune(self, key: str) -> None:
        """Delete a key if its ``EXPIREAT`` timestamp has already passed.

        Matches Redis, which compares ``EXPIREAT`` against wall-clock time.

        Args:
            key (str): Redis key to check.
        """
        expires_at = self._expires.get(key)
        if expires_at is not None and expires_at <= int(time.time()):
            self._counts.pop(key, None)
            self._sets.pop(key, None)
            self._expires.pop(key, None)

    def _set_expiry(self, key: str, expires_at: int) -> None:
        """Store ``EXPIREAT`` or delete the key immediately if already expired.

        Args:
            key (str): Redis key being written.
            expires_at (int): Unix timestamp in seconds.
        """
        self._expires[key] = expires_at
        self._prune(key)

    def count(self, prefix: str, name: str, day: date) -> int:
        """Read the recorded daily counter without assembling its Redis key.

        Args:
            prefix (str): Prefix configured on ``ProductMetrics``.
            name (str): Counter metric name.
            day (date): Calendar day to inspect.

        Returns:
            int: Accumulated count for that day, or ``0`` if nothing was written.
        """
        key = _metric_key(prefix, "count", name, day)
        self._prune(key)
        return self._counts.get(key, 0)

    def members(
        self,
        prefix: str,
        name: str,
        day: date,
        *,
        kind: ProductMetricSetKind = "unique",
    ) -> set[str]:
        """Read the recorded unique or funnel-step members for a day.

        Args:
            prefix (str): Prefix configured on ``ProductMetrics``.
            name (str): Unique metric or funnel step name.
            day (date): Calendar day to inspect.
            kind (ProductMetricSetKind): ``"unique"`` (default) for
                ``metrics.unique()`` or ``"step"`` for ``metrics.journey()``.

        Returns:
            set[str]: Copy of the stored members, or an empty set if absent.
        """
        key = _metric_key(prefix, kind, name, day)
        self._prune(key)
        return set(self._sets.get(key, ()))

    def expires_at(
        self,
        prefix: str,
        kind: ProductMetricKind,
        name: str,
        day: date,
    ) -> int | None:
        """Read the Unix expiration timestamp passed via ``EXPIREAT``.

        Args:
            prefix (str): Prefix configured on ``ProductMetrics``.
            kind (ProductMetricKind): ``"count"``, ``"unique"``, or ``"step"``.
            name (str): Metric or funnel step name.
            day (date): Calendar day to inspect.

        Returns:
            int | None: Expiration timestamp in Unix seconds, or ``None`` if no
            expiration was recorded for that key.
        """
        key = _metric_key(prefix, kind, name, day)
        self._prune(key)
        return self._expires.get(key)


__all__: list[str] = [
    "FakeProductMetricsRedis",
    "ProductMetricKind",
    "ProductMetricSetKind",
]
