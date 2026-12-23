"""Gauge reads of :class:`~tempest_fastapi_sdk.metrics.RedisLatencyStore`.

Private to :mod:`tempest_fastapi_sdk.metrics.redis_latency`, split out so the
store module stays under the file-size ceiling.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from tempest_fastapi_sdk.metrics._redis_latency_scripts import (
    EXISTS_LUA,
    GAUGE_HISTORY_READ_LUA,
    GAUGE_READ_LUA,
    HGETALL_LUA,
    PURGE_GAUGE_LUA,
    SMEMBERS_LUA,
    as_fields,
    as_list,
    epoch,
    labels_json,
    text,
)
from tempest_fastapi_sdk.metrics.latency import GaugeReading, GaugeSample

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tempest_fastapi_sdk.metrics.redis_latency import LatencyRedisClient

_READ_CHUNK: Final[int] = 200
"""Keys checked per round trip."""


class GaugeReadsMixin:
    """Gauge reads and the key listing shared by the store's reads.

    Attributes:
        prefix (str): Prefix of every Redis key.
        gauge_stale_after_s (float | None): Age after which a gauge series
            counts as stale.
        gauge_history_s (float | None): Seconds of history kept per gauge
            series; ``None`` keeps none.
    """

    _redis: LatencyRedisClient
    _clock: Callable[[], float]
    prefix: str
    gauge_stale_after_s: float | None
    gauge_history_s: float | None

    def _gauge_keys(self, key: str) -> tuple[str, str]:
        """Return the value hash and the set-time hash of one gauge.

        Args:
            key (str): The gauge name.

        Returns:
            tuple[str, str]: ``<prefix>:gauge:<key>``, ``<prefix>:gauge_at:<key>``.
        """
        return f"{self.prefix}:gauge:{key}", f"{self.prefix}:gauge_at:{key}"

    def _gauge_history_key(self, key: str, labels_text: str) -> str:
        """Return the history sorted set of one gauge series.

        Args:
            key (str): The gauge name.
            labels_text (str): The series' canonical labels JSON.

        Returns:
            str: ``<prefix>:gauge_hist:<key>:<labels_json>``.
        """
        return f"{self.prefix}:gauge_hist:{key}:{labels_text}"

    def _stale_cutoff(self, stale_after_s: float | None) -> float | None:
        """Return the epoch before which a gauge series is stale.

        Args:
            stale_after_s (float | None): Override of
                :attr:`gauge_stale_after_s`.

        Returns:
            float | None: The cut-off, or ``None`` when nothing is stale.

        Raises:
            ValueError: When ``stale_after_s`` is not positive.
        """
        age = self.gauge_stale_after_s if stale_after_s is None else stale_after_s
        if age is None:
            return None
        if age <= 0:
            raise ValueError("stale_after_s must be > 0")
        return self._clock() - float(age)

    async def gauge(
        self, key: str, *, labels: Mapping[str, str] | None = None
    ) -> float | None:
        """Read the last flushed value of a gauge.

        Args:
            key (str): The gauge name.
            labels (Mapping[str, str] | None): Its exact labels.

        Returns:
            float | None: The value, or ``None`` when never flushed, expired,
            or stale (set longer than :attr:`gauge_stale_after_s` ago).
        """
        reply = as_list(
            await self._redis.eval(
                GAUGE_READ_LUA, 2, *self._gauge_keys(key), labels_json(labels)
            )
        )
        value = reply[0] if reply else None
        if value is None or value is False:
            return None
        set_at = reply[1] if len(reply) > 1 else None
        cutoff = self._stale_cutoff(None)
        if (
            cutoff is not None
            and set_at not in (None, False)
            and float(text(set_at)) < cutoff
        ):
            return None
        return float(text(value))

    async def gauges(
        self, key: str, *, stale_after_s: float | None = None
    ) -> list[GaugeReading]:
        """Read every labelled series of a gauge, without knowing the labels.

        Args:
            key (str): The gauge name.
            stale_after_s (float | None): Leave out series set longer ago
                than this; ``None`` uses :attr:`gauge_stale_after_s`. A
                series without a set time (flushed by an SDK version that
                did not record it) is never stale.

        Returns:
            list[GaugeReading]: One reading per series, ordered by the
            canonical labels JSON; empty when the gauge has none.

        Raises:
            ValueError: When ``stale_after_s`` is not positive.
        """
        cutoff = self._stale_cutoff(stale_after_s)
        reply = as_list(await self._redis.eval(HGETALL_LUA, 2, *self._gauge_keys(key)))
        values = as_fields(reply[0] if reply else None)
        set_times = as_fields(reply[1] if len(reply) > 1 else None)
        out: list[GaugeReading] = []
        for labels_text in sorted(values):
            raw_at = set_times.get(labels_text)
            set_at = float(raw_at) if raw_at is not None else None
            if cutoff is not None and set_at is not None and set_at < cutoff:
                continue
            out.append(
                GaugeReading(
                    key=key,
                    labels=json.loads(labels_text or "{}"),
                    value=float(values[labels_text]),
                    updated_at=(
                        None if set_at is None else datetime.fromtimestamp(set_at, UTC)
                    ),
                )
            )
        return out

    async def gauge_history(
        self,
        key: str,
        *,
        labels: Mapping[str, str] | None = None,
        since: datetime | None = None,
    ) -> list[GaugeSample]:
        """Read the short history of one gauge series, oldest first.

        Samples exist only when the store that flushed the gauge has
        ``gauge_history_s`` set; a reader built without it still reads
        them. Use :meth:`gauges` first to find the label sets.

        Args:
            key (str): The gauge name.
            labels (Mapping[str, str] | None): The series' exact labels.
            since (datetime | None): Keep samples set at or after this
                timezone-aware moment. When this store has
                ``gauge_history_s``, samples older than that window are left
                out as well, even before the next flush trims them.

        Returns:
            list[GaugeSample]: One sample per flush that carried the series;
            empty when there is none.

        Raises:
            ValueError: When ``since`` is naive.
        """
        floor = float("-inf") if since is None else epoch(since)
        if self.gauge_history_s is not None:
            floor = max(floor, self._clock() - self.gauge_history_s)
        reply = await self._redis.eval(
            GAUGE_HISTORY_READ_LUA,
            1,
            self._gauge_history_key(key, labels_json(labels)),
            "-inf" if floor == float("-inf") else repr(floor),
        )
        out: list[GaugeSample] = []
        for member in as_list(reply):
            set_at, _, value = text(member).partition("|")
            out.append(
                GaugeSample(
                    at=datetime.fromtimestamp(float(set_at), UTC),
                    value=float(value),
                )
            )
        return out

    async def _live_keys(
        self, set_key: str, index_of: Callable[[str], str]
    ) -> list[str]:
        """List the members of a key set whose data still exists in Redis.

        Args:
            set_key (str): The Redis set (``<prefix>:keys``).
            index_of (Callable[[str], str]): The Redis key whose existence
                means the member still has data.

        Returns:
            list[str]: The live members, sorted.
        """
        names = sorted(
            text(item)
            for item in as_list(await self._redis.eval(SMEMBERS_LUA, 1, set_key))
        )
        live: list[str] = []
        for offset in range(0, len(names), _READ_CHUNK):
            chunk = names[offset : offset + _READ_CHUNK]
            reply = as_list(
                await self._redis.eval(
                    EXISTS_LUA, len(chunk), *(index_of(name) for name in chunk)
                )
            )
            live.extend(
                name for name, found in zip(chunk, reply, strict=False) if found
            )
        return live

    async def gauge_keys(self, prefix: str = "") -> list[str]:
        """List the gauges that have a flushed value, by prefix.

        Args:
            prefix (str): Plain-text prefix every gauge name must start with;
                ``""`` lists all.

        Returns:
            list[str]: The gauge names, sorted; empty when none matches.
        """
        live = await self._live_keys(
            f"{self.prefix}:gauge_keys", lambda key: self._gauge_keys(key)[0]
        )
        return [key for key in live if key.startswith(prefix)]

    async def purge_stale_gauges(self, *, stale_after_s: float | None = None) -> int:
        """Remove the gauge series set longer ago than ``stale_after_s``.

        Every gauge flush already does this for the gauges it writes when
        :attr:`gauge_stale_after_s` is set; this sweeps the gauges no worker
        writes any more. A series without a set time is kept.

        Args:
            stale_after_s (float | None): Age limit; ``None`` uses
                :attr:`gauge_stale_after_s`.

        Returns:
            int: Series removed.

        Raises:
            ValueError: When neither ``stale_after_s`` nor
                :attr:`gauge_stale_after_s` is set, or the age is not positive.
        """
        cutoff = self._stale_cutoff(stale_after_s)
        if cutoff is None:
            raise ValueError("pass stale_after_s or set gauge_stale_after_s")
        removed = 0
        for key in await self.gauge_keys():
            reply = await self._redis.eval(
                PURGE_GAUGE_LUA, 2, *self._gauge_keys(key), repr(cutoff)
            )
            removed += int(text(reply)) if reply is not None else 0
        return removed
