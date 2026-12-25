"""The room protocol, shared by the WebSocket router and the TCP server.

Re-exported from :mod:`tempest_rooms.session` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.session``, the module
whose code reads it.
"""

from tempest_rooms.session import RoomSession as RoomSession
from tempest_rooms.session import hello_message as hello_message
from tempest_rooms.session import ping_message as ping_message

__all__: list[str] = [
    "RoomSession",
    "hello_message",
    "ping_message",
]
