"""A cap on how many jobs one owner has queued or running.

Re-exported from :mod:`tempest_workers.tasks.slots`
(``tempest-workers``). Every name below is the object defined there, not a copy.
"""

from tempest_workers.tasks.slots import DEFAULT_SLOT_PREFIX as DEFAULT_SLOT_PREFIX
from tempest_workers.tasks.slots import OwnerSlotLimiter as OwnerSlotLimiter
from tempest_workers.tasks.slots import RedisSlotClient as RedisSlotClient
from tempest_workers.tasks.slots import SlotLimiter as SlotLimiter

__all__: list[str] = [
    "DEFAULT_SLOT_PREFIX",
    "OwnerSlotLimiter",
    "RedisSlotClient",
    "SlotLimiter",
]
