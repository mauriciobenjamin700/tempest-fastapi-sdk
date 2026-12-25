"""The refusals of the room protocol, each with a stable ``code``.

Re-exported from :mod:`tempest_rooms.errors` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.errors``, the module
whose code reads it.
"""

from tempest_rooms.errors import AlreadyInRoomError as AlreadyInRoomError
from tempest_rooms.errors import BadRequestError as BadRequestError
from tempest_rooms.errors import MessageNotAllowedError as MessageNotAllowedError
from tempest_rooms.errors import NotHostError as NotHostError
from tempest_rooms.errors import NotInRoomError as NotInRoomError
from tempest_rooms.errors import PlayerNotFoundError as PlayerNotFoundError
from tempest_rooms.errors import ProtocolVersionError as ProtocolVersionError
from tempest_rooms.errors import RateLimitedError as RateLimitedError
from tempest_rooms.errors import ResumeRejectedError as ResumeRejectedError
from tempest_rooms.errors import RoomError as RoomError
from tempest_rooms.errors import RoomFullError as RoomFullError
from tempest_rooms.errors import RoomInMatchError as RoomInMatchError
from tempest_rooms.errors import RoomNotFoundError as RoomNotFoundError
from tempest_rooms.errors import ServerFullError as ServerFullError
from tempest_rooms.errors import TooManyAttemptsError as TooManyAttemptsError
from tempest_rooms.errors import TooManyRoomsError as TooManyRoomsError
from tempest_rooms.errors import UnauthorizedError as UnauthorizedError

__all__: list[str] = [
    "AlreadyInRoomError",
    "BadRequestError",
    "MessageNotAllowedError",
    "NotHostError",
    "NotInRoomError",
    "PlayerNotFoundError",
    "ProtocolVersionError",
    "RateLimitedError",
    "ResumeRejectedError",
    "RoomError",
    "RoomFullError",
    "RoomInMatchError",
    "RoomNotFoundError",
    "ServerFullError",
    "TooManyAttemptsError",
    "TooManyRoomsError",
    "UnauthorizedError",
]
