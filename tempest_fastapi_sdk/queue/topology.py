"""Declarative queue topology, translated per transport.

Re-exported from :mod:`tempest_workers.queue.topology`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.queue.topology import (
    DEAD_LETTER_EXCHANGE_ARG as DEAD_LETTER_EXCHANGE_ARG,
)
from tempest_workers.queue.topology import (
    DEAD_LETTER_QUEUE_SUFFIX as DEAD_LETTER_QUEUE_SUFFIX,
)
from tempest_workers.queue.topology import (
    DEAD_LETTER_ROUTING_KEY_ARG as DEAD_LETTER_ROUTING_KEY_ARG,
)
from tempest_workers.queue.topology import MAX_LENGTH_ARG as MAX_LENGTH_ARG
from tempest_workers.queue.topology import MAX_PRIORITY_ARG as MAX_PRIORITY_ARG
from tempest_workers.queue.topology import MESSAGE_TTL_ARG as MESSAGE_TTL_ARG
from tempest_workers.queue.topology import QUEUE_TYPE_ARG as QUEUE_TYPE_ARG
from tempest_workers.queue.topology import BaseStrEnum as BaseStrEnum
from tempest_workers.queue.topology import DeadLetterSpec as DeadLetterSpec
from tempest_workers.queue.topology import ExchangeBinding as ExchangeBinding
from tempest_workers.queue.topology import ExchangeKindEnum as ExchangeKindEnum
from tempest_workers.queue.topology import ExchangeSpec as ExchangeSpec
from tempest_workers.queue.topology import OffsetResetEnum as OffsetResetEnum
from tempest_workers.queue.topology import QueueSpec as QueueSpec
from tempest_workers.queue.topology import QueueTypeEnum as QueueTypeEnum
from tempest_workers.queue.topology import TransportEnum as TransportEnum
from tempest_workers.queue.topology import (
    UnsupportedTopologyError as UnsupportedTopologyError,
)
from tempest_workers.queue.topology import channel_name as channel_name
from tempest_workers.queue.topology import detect_transport as detect_transport
from tempest_workers.queue.topology import rabbit_arguments as rabbit_arguments
from tempest_workers.queue.topology import require_supported as require_supported
from tempest_workers.queue.topology import resolve_channel as resolve_channel
from tempest_workers.queue.topology import to_rabbit_exchange as to_rabbit_exchange
from tempest_workers.queue.topology import to_rabbit_queue as to_rabbit_queue
from tempest_workers.queue.topology import unsupported_fields as unsupported_fields

__all__: list[str] = [
    "DEAD_LETTER_EXCHANGE_ARG",
    "DEAD_LETTER_QUEUE_SUFFIX",
    "DEAD_LETTER_ROUTING_KEY_ARG",
    "MAX_LENGTH_ARG",
    "MAX_PRIORITY_ARG",
    "MESSAGE_TTL_ARG",
    "QUEUE_TYPE_ARG",
    "DeadLetterSpec",
    "ExchangeBinding",
    "ExchangeKindEnum",
    "ExchangeSpec",
    "OffsetResetEnum",
    "QueueSpec",
    "QueueTypeEnum",
    "TransportEnum",
    "UnsupportedTopologyError",
    "channel_name",
    "detect_transport",
    "rabbit_arguments",
    "require_supported",
    "resolve_channel",
    "to_rabbit_exchange",
    "to_rabbit_queue",
    "unsupported_fields",
]
