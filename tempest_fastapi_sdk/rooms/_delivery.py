"""Bounded delivery of one message to the players of a room.

Re-exported from :mod:`tempest_rooms._delivery` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms._delivery``, the module
whose code reads it.
"""

from tempest_rooms._delivery import CLOSE_TIMEOUT_SECONDS as CLOSE_TIMEOUT_SECONDS
from tempest_rooms._delivery import TextRoomPeer as TextRoomPeer
from tempest_rooms._delivery import close_quietly as close_quietly
from tempest_rooms._delivery import encode_message as encode_message
from tempest_rooms._delivery import send_frame as send_frame
from tempest_rooms._delivery import send_message as send_message

__all__: list[str] = [
    "CLOSE_TIMEOUT_SECONDS",
    "TextRoomPeer",
    "close_quietly",
    "encode_message",
    "send_frame",
    "send_message",
]
