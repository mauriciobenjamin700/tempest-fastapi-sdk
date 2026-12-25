"""The JSON shapes of a room and of a player.

Re-exported from :mod:`tempest_rooms.snapshots` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.snapshots``, the module
whose code reads it.
"""

from tempest_rooms.snapshots import RoomPlayerDict as RoomPlayerDict
from tempest_rooms.snapshots import RoomSnapshotDict as RoomSnapshotDict
from tempest_rooms.snapshots import RoomState as RoomState

__all__: list[str] = [
    "RoomPlayerDict",
    "RoomSnapshotDict",
    "RoomState",
]
