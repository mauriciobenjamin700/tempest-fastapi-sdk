"""FastStream-backed message queue primitives.

Imports the optional ``faststream`` package lazily so the rest of the
SDK remains importable when the ``[queue]`` extra is not installed.

``MessageBroker`` is the recommended typed, transport-agnostic facade
(constructors, ``@on`` / class-based consumers, channel-first publish).
``AsyncQueueManager`` is a minimal lifecycle wrapper around an injected
broker (renamed from ``AsyncBrokerManager``, kept as a deprecated alias).
"""

from typing import TYPE_CHECKING

from tempest_fastapi_sdk.core.deprecation import deprecated_module_getattr
from tempest_fastapi_sdk.queue.broker import MessageBroker as MessageBroker
from tempest_fastapi_sdk.queue.broker import PublishResult as PublishResult
from tempest_fastapi_sdk.queue.broker import QueuePublisher as QueuePublisher
from tempest_fastapi_sdk.queue.consumer import Consumer as Consumer
from tempest_fastapi_sdk.queue.consumer import Subscription as Subscription
from tempest_fastapi_sdk.queue.consumer import subscribe as subscribe
from tempest_fastapi_sdk.queue.dedup import (
    ConcurrentDeliveryError as ConcurrentDeliveryError,
)
from tempest_fastapi_sdk.queue.dedup import DedupStateEnum as DedupStateEnum
from tempest_fastapi_sdk.queue.dedup import DedupStore as DedupStore
from tempest_fastapi_sdk.queue.dedup import MemoryDedupStore as MemoryDedupStore
from tempest_fastapi_sdk.queue.dedup import RedisDedupStore as RedisDedupStore
from tempest_fastapi_sdk.queue.manager import AsyncQueueManager as AsyncQueueManager
from tempest_fastapi_sdk.queue.publisher import Publisher as Publisher
from tempest_fastapi_sdk.queue.reliability import (
    ConsumerRetryPolicy as ConsumerRetryPolicy,
)
from tempest_fastapi_sdk.queue.reliability import QueueMetrics as QueueMetrics
from tempest_fastapi_sdk.queue.reliability import RetryTopology as RetryTopology
from tempest_fastapi_sdk.queue.reliability import (
    delivery_attempt as delivery_attempt,
)
from tempest_fastapi_sdk.queue.reliability import retry_queues as retry_queues
from tempest_fastapi_sdk.queue.topology import DeadLetterSpec as DeadLetterSpec
from tempest_fastapi_sdk.queue.topology import ExchangeBinding as ExchangeBinding
from tempest_fastapi_sdk.queue.topology import ExchangeKindEnum as ExchangeKindEnum
from tempest_fastapi_sdk.queue.topology import ExchangeSpec as ExchangeSpec
from tempest_fastapi_sdk.queue.topology import OffsetResetEnum as OffsetResetEnum
from tempest_fastapi_sdk.queue.topology import QueueSpec as QueueSpec
from tempest_fastapi_sdk.queue.topology import QueueTypeEnum as QueueTypeEnum
from tempest_fastapi_sdk.queue.topology import TransportEnum as TransportEnum
from tempest_fastapi_sdk.queue.topology import (
    UnsupportedTopologyError as UnsupportedTopologyError,
)
from tempest_fastapi_sdk.queue.tracing import consume_span as consume_span
from tempest_fastapi_sdk.queue.tracing import extract_context as extract_context
from tempest_fastapi_sdk.queue.tracing import inject_context as inject_context

__all__: list[str] = [
    "AsyncQueueManager",
    "ConcurrentDeliveryError",
    "Consumer",
    "ConsumerRetryPolicy",
    "DeadLetterSpec",
    "DedupStateEnum",
    "DedupStore",
    "ExchangeBinding",
    "ExchangeKindEnum",
    "ExchangeSpec",
    "MemoryDedupStore",
    "MessageBroker",
    "OffsetResetEnum",
    "PublishResult",
    "Publisher",
    "QueueMetrics",
    "QueuePublisher",
    "QueueSpec",
    "QueueTypeEnum",
    "RedisDedupStore",
    "RetryTopology",
    "Subscription",
    "TransportEnum",
    "UnsupportedTopologyError",
    "consume_span",
    "delivery_attempt",
    "extract_context",
    "inject_context",
    "retry_queues",
    "subscribe",
]

if TYPE_CHECKING:
    from tempest_fastapi_sdk.queue.manager import (
        AsyncBrokerManager as AsyncBrokerManager,
    )
else:
    __getattr__ = deprecated_module_getattr(__name__, globals())
