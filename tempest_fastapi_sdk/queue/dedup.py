"""Consume-side deduplication for an at-least-once transport.

Re-exported from :mod:`tempest_workers.queue.dedup`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.queue.dedup import (
    DEFAULT_CLAIM_TTL_SECONDS as DEFAULT_CLAIM_TTL_SECONDS,
)
from tempest_workers.queue.dedup import (
    DEFAULT_DEDUP_TTL_SECONDS as DEFAULT_DEDUP_TTL_SECONDS,
)
from tempest_workers.queue.dedup import DONE as DONE
from tempest_workers.queue.dedup import IN_FLIGHT as IN_FLIGHT
from tempest_workers.queue.dedup import MESSAGE_ID_HEADER as MESSAGE_ID_HEADER
from tempest_workers.queue.dedup import BaseStrEnum as BaseStrEnum
from tempest_workers.queue.dedup import (
    ConcurrentDeliveryError as ConcurrentDeliveryError,
)
from tempest_workers.queue.dedup import DedupStateEnum as DedupStateEnum
from tempest_workers.queue.dedup import DedupStore as DedupStore
from tempest_workers.queue.dedup import MemoryDedupStore as MemoryDedupStore
from tempest_workers.queue.dedup import RedisDedupStore as RedisDedupStore
from tempest_workers.queue.dedup import RenewableDedupStore as RenewableDedupStore
from tempest_workers.queue.dedup import consumer_scope as consumer_scope
from tempest_workers.queue.dedup import make_dedup_middleware as make_dedup_middleware
from tempest_workers.queue.dedup import message_key as message_key

__all__: list[str] = [
    "DEFAULT_CLAIM_TTL_SECONDS",
    "DEFAULT_DEDUP_TTL_SECONDS",
    "DONE",
    "IN_FLIGHT",
    "MESSAGE_ID_HEADER",
    "ConcurrentDeliveryError",
    "DedupStateEnum",
    "DedupStore",
    "MemoryDedupStore",
    "RedisDedupStore",
    "RenewableDedupStore",
    "consumer_scope",
    "make_dedup_middleware",
    "message_key",
]
