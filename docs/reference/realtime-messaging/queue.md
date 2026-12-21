---
description: "Fila de mensagens sobre o FastStream: publisher, consumer, topologia, retry, dedup e tracing."
---

# `tempest_fastapi_sdk.queue`

Fila de mensagens sobre o FastStream: publisher, consumer, topologia, retry, dedup e tracing.

[« Tempo real e mensageria](../realtime-messaging.md)

---

::: tempest_fastapi_sdk.queue
    options:
      inherited_members:
        - dead_letter
        - declare_retry_topology
        - declare_topology
        - kafka
        - kafka_from_settings
        - nats
        - rabbitmq
        - redis
        - replay_dead_letters

::: tempest_fastapi_sdk.queue.broker.PublishResult
::: tempest_fastapi_sdk.queue.broker.QueuePublisher
::: tempest_fastapi_sdk.queue.publisher.Publisher
::: tempest_fastapi_sdk.queue.consumer.Subscription
::: tempest_fastapi_sdk.queue.topology.QueueSpec
::: tempest_fastapi_sdk.queue.topology.DeadLetterSpec
::: tempest_fastapi_sdk.queue.topology.ExchangeSpec
::: tempest_fastapi_sdk.queue.topology.ExchangeBinding
::: tempest_fastapi_sdk.queue.topology.ExchangeKindEnum
::: tempest_fastapi_sdk.queue.topology.OffsetResetEnum
::: tempest_fastapi_sdk.queue.topology.QueueTypeEnum
::: tempest_fastapi_sdk.queue.topology.TransportEnum
::: tempest_fastapi_sdk.queue.topology.UnsupportedTopologyError
::: tempest_fastapi_sdk.queue.reliability.ConsumerRetryPolicy
::: tempest_fastapi_sdk.queue.reliability.RetryTopology
::: tempest_fastapi_sdk.queue.reliability.retry_queues
::: tempest_fastapi_sdk.queue.reliability.delivery_attempt
::: tempest_fastapi_sdk.queue.reliability.QueueMetrics
::: tempest_fastapi_sdk.queue.reliability.PUBLISHED_AT_HEADER
::: tempest_fastapi_sdk.queue.dedup.DedupStore
::: tempest_fastapi_sdk.queue.dedup.DedupStateEnum
::: tempest_fastapi_sdk.queue.dedup.MemoryDedupStore
::: tempest_fastapi_sdk.queue.dedup.RedisDedupStore
::: tempest_fastapi_sdk.queue.dedup.ConcurrentDeliveryError
::: tempest_fastapi_sdk.queue.tracing.consume_span
::: tempest_fastapi_sdk.queue.tracing.inject_context
::: tempest_fastapi_sdk.queue.tracing.extract_context
    options:
      show_root_toc_entry: false
      show_submodules: false
      members_order: source
      filters:
        - "!^_"
