"""Game rooms over raw TCP, for a client that does not speak WebSocket.

Re-exported from :mod:`tempest_rooms.tcp` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.tcp``, the module
whose code reads it.
"""

from tempest_rooms.tcp import DEFAULT_MAX_FRAME_BYTES as DEFAULT_MAX_FRAME_BYTES
from tempest_rooms.tcp import DEFAULT_MAX_READ_BYTES as DEFAULT_MAX_READ_BYTES
from tempest_rooms.tcp import FRAME_BINARY as FRAME_BINARY
from tempest_rooms.tcp import FRAME_HEADER as FRAME_HEADER
from tempest_rooms.tcp import FRAME_JSON as FRAME_JSON
from tempest_rooms.tcp import FrameTooLargeError as FrameTooLargeError
from tempest_rooms.tcp import TCPRoomPeer as TCPRoomPeer
from tempest_rooms.tcp import encode_frame as encode_frame
from tempest_rooms.tcp import read_frame as read_frame
from tempest_rooms.tcp import serve_game_rooms_tcp as serve_game_rooms_tcp

__all__: list[str] = [
    "DEFAULT_MAX_FRAME_BYTES",
    "DEFAULT_MAX_READ_BYTES",
    "FRAME_BINARY",
    "FRAME_HEADER",
    "FRAME_JSON",
    "FrameTooLargeError",
    "TCPRoomPeer",
    "encode_frame",
    "read_frame",
    "serve_game_rooms_tcp",
]
