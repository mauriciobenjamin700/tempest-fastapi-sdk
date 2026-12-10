"""The plain-dict views of a room: what its players see of it.

:meth:`~tempest_fastapi_sdk.rooms.RoomMember.public` and
:meth:`~tempest_fastapi_sdk.rooms.Room.snapshot` build these, and the
WebSocket and TCP adapters send them as JSON. They live apart from
:mod:`tempest_fastapi_sdk.rooms.registry` so the registry stays under the
repository's file-size ceiling; import them from
:mod:`tempest_fastapi_sdk.rooms`.
"""

from __future__ import annotations

from typing import Literal, TypedDict

RoomState = Literal["lobby", "playing"]
"""``lobby`` takes new players; ``playing`` refuses them by default."""


class RoomPlayerDict(TypedDict):
    """One player as the other players see it, from :meth:`RoomMember.public`.

    Attributes:
        player_id (str): The player's id.
        name (str): The display name.
        slot (int): The seat in the room.
        connected (bool): Whether the player has a live connection.
    """

    player_id: str
    name: str
    slot: int
    connected: bool


class RoomSnapshotDict(TypedDict):
    """A room as its players see it, from :meth:`Room.snapshot`.

    Attributes:
        code (str): The code players join with.
        host_id (str | None): The host's player id.
        state (RoomState): ``lobby`` or ``playing``.
        max_players (int): Slots.
        players (list[RoomPlayerDict]): The players, ordered by slot.
    """

    code: str
    host_id: str | None
    state: RoomState
    max_players: int
    players: list[RoomPlayerDict]


__all__: list[str] = ["RoomPlayerDict", "RoomSnapshotDict", "RoomState"]
