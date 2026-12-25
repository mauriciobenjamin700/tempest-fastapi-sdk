"""The rules every room of a registry follows.

Re-exported from :mod:`tempest_rooms.policy` (``tempest-rooms``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_rooms.policy``, the module
whose code reads it.
"""

from tempest_rooms.policy import BROADCAST_SLOT as BROADCAST_SLOT
from tempest_rooms.policy import DEFAULT_CONTROL_BURST as DEFAULT_CONTROL_BURST
from tempest_rooms.policy import (
    DEFAULT_CONTROL_MESSAGES_PER_SECOND as DEFAULT_CONTROL_MESSAGES_PER_SECOND,
)
from tempest_rooms.policy import (
    DEFAULT_FAILED_JOIN_WINDOW_SECONDS as DEFAULT_FAILED_JOIN_WINDOW_SECONDS,
)
from tempest_rooms.policy import DEFAULT_MAX_FAILED_JOINS as DEFAULT_MAX_FAILED_JOINS
from tempest_rooms.policy import (
    DEFAULT_MAX_FAILED_JOINS_PER_OWNER as DEFAULT_MAX_FAILED_JOINS_PER_OWNER,
)
from tempest_rooms.policy import (
    DEFAULT_MAX_ROOMS_PER_OWNER as DEFAULT_MAX_ROOMS_PER_OWNER,
)
from tempest_rooms.policy import (
    TOO_MANY_ATTEMPTS_CLOSE_CODE as TOO_MANY_ATTEMPTS_CLOSE_CODE,
)
from tempest_rooms.policy import ControlBudget as ControlBudget
from tempest_rooms.policy import FailedJoinLedger as FailedJoinLedger
from tempest_rooms.policy import RoomPolicy as RoomPolicy

__all__: list[str] = [
    "BROADCAST_SLOT",
    "DEFAULT_CONTROL_BURST",
    "DEFAULT_CONTROL_MESSAGES_PER_SECOND",
    "DEFAULT_FAILED_JOIN_WINDOW_SECONDS",
    "DEFAULT_MAX_FAILED_JOINS",
    "DEFAULT_MAX_FAILED_JOINS_PER_OWNER",
    "DEFAULT_MAX_ROOMS_PER_OWNER",
    "TOO_MANY_ATTEMPTS_CLOSE_CODE",
    "ControlBudget",
    "FailedJoinLedger",
    "RoomPolicy",
]
