"""The rules every room of a :class:`~tempest_fastapi_sdk.rooms.RoomRegistry` follows.

:class:`RoomPolicy` lived in :mod:`tempest_fastapi_sdk.rooms.registry` until
1.6.1 and is still importable from there. It moved here with the abuse
limits (rooms per owner, failed joins), which keep their bookkeeping in
:class:`FailedJoinLedger` so the registry stays under the file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

BROADCAST_SLOT: Final[int] = 0xFF
"""Destination slot of a binary frame meant for every other player."""

TOO_MANY_ATTEMPTS_CLOSE_CODE: Final[int] = 4429
"""Close code sent to a connection that ran out of failed ``join`` attempts.

In the application range of RFC 6455, mirroring HTTP ``429``. The client
gets ``{"type": "error", "code": "too_many_attempts"}`` first, then the
close (over TCP, the ``{"type": "close"}`` frame).
"""

DEFAULT_MAX_ROOMS_PER_OWNER: Final[int] = 8
"""Default cap on the rooms one owner holds open at once."""

DEFAULT_MAX_FAILED_JOINS: Final[int] = 5
"""Default number of failed ``join`` attempts one connection may make."""

DEFAULT_MAX_FAILED_JOINS_PER_OWNER: Final[int] = 20
"""Default number of failed ``join`` attempts one owner may make per window."""

DEFAULT_FAILED_JOIN_WINDOW_SECONDS: Final[float] = 60.0
"""Default window over which an owner's failed ``join`` attempts are counted."""

_LEDGER_MAX_OWNERS: Final[int] = 100_000
"""Owners :class:`FailedJoinLedger` remembers before it evicts the oldest."""


@dataclass(frozen=True, slots=True)
class RoomPolicy:
    """The rules every room of a registry follows.

    An *owner* is who a room or a failed join is charged to: the identity's
    ``player_id`` when the registry resolves identities, otherwise the key
    the transport passes for the connection (the peer address on the
    WebSocket router and the TCP server). A guest with no key is charged to
    nobody, and only ``max_rooms`` and ``max_failed_joins`` bound them.

    Attributes:
        max_players (int): Slots per room, ``2`` to ``255``.
        protocol_version (str | None): Version every client must announce on
            ``create`` / ``join``; a mismatch is refused with
            ``version_mismatch``. ``None`` accepts any.
        reconnect_grace_seconds (float): How long a dropped player's seat is
            kept for a ``resume``; ``0`` removes it at once.
        messages_per_second (float): Sustained relay rate allowed per
            player, JSON and binary together (token bucket).
        burst (int): Messages a player may send at once above the rate.
        max_rooms (int): Rooms the registry holds at most, shared first come
            first served by every owner.
        code_length (int): Characters in a room code, ``4`` to ``12``.
        lock_when_playing (bool): Refuse ``join`` while the room is
            ``playing``; a ``resume`` is always allowed.
        allowed_message_types (frozenset[str] | None): When set, a relayed
            JSON ``data`` must be an object whose ``type`` is listed here.
        max_name_length (int): Characters kept of a player name.
        max_rooms_per_owner (int | None): Rooms one owner may hold open at
            once, counting rooms whose creator dropped and that wait out the
            grace window; beyond it ``create`` is refused with
            ``too_many_rooms``. Without it one account, or one address,
            filled ``max_rooms`` and every other player got
            ``server_full``. ``None`` disables the cap.
        max_failed_joins (int | None): ``join`` attempts naming no open room
            one connection may make; the next ``join`` is refused with
            ``too_many_attempts`` and the connection is closed with
            :data:`TOO_MANY_ATTEMPTS_CLOSE_CODE`. A 4-character code has
            ``32**4`` values, so an unthrottled connection found one of
            1000 open rooms in about a thousand guesses. ``None`` disables
            the limit.
        max_failed_joins_per_owner (int | None): Failed ``join`` attempts
            one owner may make within ``failed_join_window_seconds``, across
            all of its connections; beyond it every ``join`` of that owner
            is refused with ``too_many_attempts`` until the window ends.
            ``None`` disables the limit.
        failed_join_window_seconds (float): Length of the window of
            ``max_failed_joins_per_owner``.

    Raises:
        ValueError: When a bound is out of range.
    """

    max_players: int = 4
    protocol_version: str | None = None
    reconnect_grace_seconds: float = 10.0
    messages_per_second: float = 120.0
    burst: int = 240
    max_rooms: int = 1000
    code_length: int = 4
    lock_when_playing: bool = True
    allowed_message_types: frozenset[str] | None = None
    max_name_length: int = 24
    max_rooms_per_owner: int | None = DEFAULT_MAX_ROOMS_PER_OWNER
    max_failed_joins: int | None = DEFAULT_MAX_FAILED_JOINS
    max_failed_joins_per_owner: int | None = DEFAULT_MAX_FAILED_JOINS_PER_OWNER
    failed_join_window_seconds: float = DEFAULT_FAILED_JOIN_WINDOW_SECONDS

    def __post_init__(self) -> None:
        """Refuse bounds no room could follow.

        Raises:
            ValueError: When a bound is out of range.
        """
        if not 2 <= self.max_players < BROADCAST_SLOT:
            raise ValueError("max_players must be between 2 and 254")
        if self.reconnect_grace_seconds < 0:
            raise ValueError("reconnect_grace_seconds must not be negative")
        if self.messages_per_second <= 0 or self.burst < 1:
            raise ValueError("messages_per_second must be > 0 and burst >= 1")
        if self.max_rooms < 1:
            raise ValueError("max_rooms must be at least 1")
        if not 4 <= self.code_length <= 12:
            raise ValueError("code_length must be between 4 and 12")
        if self.max_name_length < 1:
            raise ValueError("max_name_length must be at least 1")
        for name in (
            "max_rooms_per_owner",
            "max_failed_joins",
            "max_failed_joins_per_owner",
        ):
            value: int | None = getattr(self, name)
            if value is not None and value < 1:
                raise ValueError(f"{name} must be at least 1 or None")
        if self.failed_join_window_seconds <= 0:
            raise ValueError("failed_join_window_seconds must be positive")


class FailedJoinLedger:
    """Failed ``join`` attempts per owner, in fixed windows.

    Each owner has a counter and the start of its window; a window older
    than ``window_seconds`` starts over at the next failure. Memory is
    bounded: expired windows are dropped once the ledger holds
    ``max_owners`` owners, and if every window is still live the oldest
    owner is evicted (a fresh budget for it, never a refusal for anyone).
    """

    def __init__(
        self,
        *,
        limit: int | None,
        window_seconds: float,
        clock: Callable[[], float],
        max_owners: int = _LEDGER_MAX_OWNERS,
    ) -> None:
        """Start an empty ledger.

        Args:
            limit (int | None): Failures allowed per window; ``None`` never
                refuses and records nothing.
            window_seconds (float): Window length.
            clock (Callable[[], float]): Monotonic time source.
            max_owners (int): Owners remembered before eviction.
        """
        self.limit: int | None = limit
        self.window_seconds: float = window_seconds
        self._clock: Callable[[], float] = clock
        self._max_owners: int = max_owners
        self._failures: dict[str, tuple[int, float]] = {}

    def blocked(self, owner: str | None) -> bool:
        """Whether ``owner`` used up its failures in the current window.

        Args:
            owner (str | None): The owner; ``None`` is never blocked.

        Returns:
            bool: ``True`` when the next ``join`` must be refused.
        """
        if self.limit is None or owner is None:
            return False
        entry = self._failures.get(owner)
        if entry is None:
            return False
        count, started = entry
        if self._clock() - started >= self.window_seconds:
            del self._failures[owner]
            return False
        return count >= self.limit

    def record(self, owner: str | None) -> None:
        """Count one failed ``join`` of ``owner``.

        Args:
            owner (str | None): The owner; ``None`` is not recorded.
        """
        if self.limit is None or owner is None:
            return
        now = self._clock()
        entry = self._failures.get(owner)
        if entry is None or now - entry[1] >= self.window_seconds:
            self._failures.pop(owner, None)
            self._make_room(now)
            self._failures[owner] = (1, now)
            return
        self._failures[owner] = (entry[0] + 1, entry[1])

    def _make_room(self, now: float) -> None:
        """Keep the ledger under ``max_owners`` before a new owner is added.

        Args:
            now (float): The current clock reading.
        """
        if len(self._failures) < self._max_owners:
            return
        expired = [
            owner
            for owner, (_, started) in self._failures.items()
            if now - started >= self.window_seconds
        ]
        for owner in expired:
            del self._failures[owner]
        while len(self._failures) >= self._max_owners:
            del self._failures[next(iter(self._failures))]


__all__: list[str] = [
    "BROADCAST_SLOT",
    "DEFAULT_FAILED_JOIN_WINDOW_SECONDS",
    "DEFAULT_MAX_FAILED_JOINS",
    "DEFAULT_MAX_FAILED_JOINS_PER_OWNER",
    "DEFAULT_MAX_ROOMS_PER_OWNER",
    "TOO_MANY_ATTEMPTS_CLOSE_CODE",
    "FailedJoinLedger",
    "RoomPolicy",
]
