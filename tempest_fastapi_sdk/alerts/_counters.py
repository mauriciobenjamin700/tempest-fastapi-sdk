"""The notifier's own in-memory counter store: bounded, and O(log n) per write.

Private: :class:`~tempest_fastapi_sdk.alerts.AlertNotifier` builds it when no
backend is passed, and falls back to it when the shared one fails.
"""

from __future__ import annotations

import heapq
import math
import time
from collections import OrderedDict
from collections.abc import Callable


class BoundedMemoryCounters:
    """A process-local ``ThrottleBackend`` that holds at most ``max_keys`` keys.

    The general-purpose ``InMemoryThrottleBackend`` scans every key on each
    ``incr`` to drop the expired ones, and keeps whatever it is given. Behind
    the notifier that is a problem: the app-error fingerprint carries the
    ``code`` the (public) client chose, every distinct one leaves a counter
    for the window and a held-back count for 24 hours, and each alert then
    walked all of them on the event loop.

    Here expiry is a min-heap, so a write pops only the keys that are due,
    and the store keeps the ``max_keys`` most recently touched keys,
    dropping the least recently touched beyond that. A dropped key is an
    old fingerprint's counter or its held-back count — the worst outcome is
    one more e-mail for that fingerprint, or a lower ``suppressed`` figure.
    The per-source ceiling is touched on every first occurrence, so a flood
    of new fingerprints keeps it at the recent end instead of evicting it.

    Attributes:
        max_keys (int): How many keys the store keeps.
    """

    def __init__(
        self,
        *,
        max_keys: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Build an empty store.

        Args:
            max_keys (int): How many keys to keep. Must be ``>= 1``.
            clock (Callable[[], float]): Returns the current time in
                seconds; :func:`time.monotonic` by default.

        Raises:
            ValueError: If ``max_keys < 1``.
        """
        if max_keys < 1:
            raise ValueError("max_keys must be >= 1")
        self.max_keys: int = max_keys
        self._clock: Callable[[], float] = clock
        self._counters: OrderedDict[str, tuple[int, float | None]] = OrderedDict()
        self._expiries: list[tuple[float, str]] = []

    def _live(self, name: str) -> tuple[int, float | None] | None:
        """Return the entry under ``name`` unless it is absent or expired.

        Args:
            name (str): The key.

        Returns:
            tuple[int, float | None] | None: ``(count, expires_at)``, or
            ``None``.
        """
        entry = self._counters.get(name)
        if entry is None:
            return None
        expires_at = entry[1]
        if expires_at is not None and expires_at <= self._clock():
            del self._counters[name]
            return None
        return entry

    def _evict(self) -> None:
        """Drop the keys that are due, then the oldest beyond ``max_keys``.

        A heap entry whose key was re-expired, deleted or evicted since is
        skipped. When stale entries make the heap outgrow twice the store,
        it is rebuilt from the live keys, so its size stays bounded too.
        """
        now = self._clock()
        while self._expiries and self._expiries[0][0] <= now:
            _, name = heapq.heappop(self._expiries)
            entry = self._counters.get(name)
            if entry is not None and entry[1] is not None and entry[1] <= now:
                del self._counters[name]
        while len(self._counters) > self.max_keys:
            self._counters.popitem(last=False)
        if len(self._expiries) > 2 * self.max_keys:
            self._expiries = [
                (expires_at, name)
                for name, (_, expires_at) in self._counters.items()
                if expires_at is not None
            ]
            heapq.heapify(self._expiries)

    async def incr(self, name: str, /) -> int:
        """Increment ``name`` and return the new count, like Redis ``INCR``.

        Args:
            name (str): The key.

        Returns:
            int: The count after the increment.
        """
        entry = self._live(name)
        count = (entry[0] if entry is not None else 0) + 1
        self._counters[name] = (count, entry[1] if entry is not None else None)
        self._counters.move_to_end(name)
        self._evict()
        return count

    async def expire(self, name: str, seconds: int, /) -> None:
        """Set a TTL on ``name``; an absent key stays absent, like ``EXPIRE``.

        Args:
            name (str): The key.
            seconds (int): Seconds until it expires.
        """
        entry = self._live(name)
        if entry is None:
            return
        expires_at = self._clock() + seconds
        self._counters[name] = (entry[0], expires_at)
        heapq.heappush(self._expiries, (expires_at, name))

    async def ttl(self, name: str, /) -> int:
        """Return the seconds left on ``name``, the way Redis ``TTL`` does.

        Args:
            name (str): The key.

        Returns:
            int: ``-2`` when absent, ``-1`` without a TTL, otherwise the
            seconds left rounded up.
        """
        entry = self._live(name)
        if entry is None:
            return -2
        if entry[1] is None:
            return -1
        return math.ceil(entry[1] - self._clock())

    async def get(self, name: str, /) -> str | None:
        """Return the count under ``name`` as text.

        Args:
            name (str): The key.

        Returns:
            str | None: The count, or ``None`` when absent or expired.
        """
        entry = self._live(name)
        return None if entry is None else str(entry[0])

    async def delete(self, name: str, /) -> None:
        """Delete ``name``, present or not.

        Args:
            name (str): The key.
        """
        self._counters.pop(name, None)


__all__: list[str] = ["BoundedMemoryCounters"]
