"""Rooms, players and message relay of a multiplayer game server.

Re-exported from :mod:`tempest_rooms.registry` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.registry``, the module
whose code reads it.
"""

from tempest_rooms.registry import BROADCAST_SLOT as BROADCAST_SLOT
from tempest_rooms.registry import (
    DEFAULT_SEND_TIMEOUT_SECONDS as DEFAULT_SEND_TIMEOUT_SECONDS,
)
from tempest_rooms.registry import REPLACED_CLOSE_CODE as REPLACED_CLOSE_CODE
from tempest_rooms.registry import ROOM_CODE_ALPHABET as ROOM_CODE_ALPHABET
from tempest_rooms.registry import SLOW_CONSUMER_CLOSE_CODE as SLOW_CONSUMER_CLOSE_CODE
from tempest_rooms.registry import IdentityResolver as IdentityResolver
from tempest_rooms.registry import Room as Room
from tempest_rooms.registry import RoomIdentity as RoomIdentity
from tempest_rooms.registry import RoomMember as RoomMember
from tempest_rooms.registry import RoomPeer as RoomPeer
from tempest_rooms.registry import RoomPolicy as RoomPolicy
from tempest_rooms.registry import RoomRegistry as RoomRegistry
from tempest_rooms.registry import RoomState as RoomState

__all__: list[str] = [
    "BROADCAST_SLOT",
    "DEFAULT_SEND_TIMEOUT_SECONDS",
    "REPLACED_CLOSE_CODE",
    "ROOM_CODE_ALPHABET",
    "SLOW_CONSUMER_CLOSE_CODE",
    "IdentityResolver",
    "Room",
    "RoomIdentity",
    "RoomMember",
    "RoomPeer",
    "RoomPolicy",
    "RoomRegistry",
    "RoomState",
]
