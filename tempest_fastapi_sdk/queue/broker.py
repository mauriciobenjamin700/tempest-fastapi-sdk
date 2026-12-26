"""``MessageBroker`` — a typed, transport-agnostic facade over FastStream.

The code lives in :mod:`tempest_workers.queue.broker`
(``tempest-workers``). :class:`MessageBroker` adds only the FastAPI adapter
:attr:`~tempest_fastapi_sdk.core.lifespan.LifespanDependencyMixin.lifespan_dependency`;
a test that monkeypatches a module global patches the ``tempest_workers`` one.
"""

from __future__ import annotations

from tempest_workers.queue.broker import (
    DEAD_LETTER_ACK_POLICIES as DEAD_LETTER_ACK_POLICIES,
)
from tempest_workers.queue.broker import Handler as Handler
from tempest_workers.queue.broker import MessageBroker as _MessageBroker
from tempest_workers.queue.broker import PublisherT as PublisherT
from tempest_workers.queue.broker import PublishResult as PublishResult
from tempest_workers.queue.broker import QueuePublisher as QueuePublisher
from tempest_workers.queue.dedup import (
    DEFAULT_DEDUP_TTL_SECONDS as DEFAULT_DEDUP_TTL_SECONDS,
)
from tempest_workers.queue.dedup import MESSAGE_ID_HEADER as MESSAGE_ID_HEADER
from tempest_workers.queue.dedup import make_dedup_middleware as make_dedup_middleware
from tempest_workers.queue.publisher import Publisher as Publisher
from tempest_workers.queue.reliability import PUBLISHED_AT_HEADER as PUBLISHED_AT_HEADER
from tempest_workers.queue.reliability import RetryTopology as RetryTopology
from tempest_workers.queue.topology import ExchangeSpec as ExchangeSpec
from tempest_workers.queue.topology import OffsetResetEnum as OffsetResetEnum
from tempest_workers.queue.topology import QueueSpec as QueueSpec
from tempest_workers.queue.topology import TransportEnum as TransportEnum
from tempest_workers.queue.topology import (
    UnsupportedTopologyError as UnsupportedTopologyError,
)
from tempest_workers.queue.topology import channel_name as channel_name
from tempest_workers.queue.topology import detect_transport as detect_transport
from tempest_workers.queue.topology import resolve_channel as resolve_channel
from tempest_workers.queue.topology import to_rabbit_exchange as to_rabbit_exchange
from tempest_workers.queue.tracing import inject_context as inject_context
from tempest_workers.queue.tracing import (
    make_tracing_middleware as make_tracing_middleware,
)

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin


class MessageBroker(_MessageBroker, LifespanDependencyMixin["MessageBroker"]):
    """The ``tempest-workers`` class of this name, with ``lifespan_dependency``."""


__all__: list[str] = [
    "DEAD_LETTER_ACK_POLICIES",
    "MessageBroker",
    "PublishResult",
    "QueuePublisher",
]
