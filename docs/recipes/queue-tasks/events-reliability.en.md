---
description: "Use to stop losing events that fail in the consumer; covers dead-letter, broker-delayed retry, metrics, prefetch, idempotency and tracing through the queue."
---

# Event-path reliability

Use to stop losing failing messages: dead-letter, delayed retry, metrics, prefetch, idempotency and tracing through the queue.

Part of the [Queues and Tasks](../queue-tasks.md) recipe.

The consumer policy is `REJECT_ON_ERROR`. A handler that raises issues `basic.reject` with `requeue=False` — no loop, and **gone**. Three pieces close that, mirroring what `TaskQueue` already has.

## Dead-letter: a failure becomes a record

```python
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.tasks import DbDeadLetterSink


def wire_dead_letter(mq: MessageBroker, sink: DbDeadLetterSink) -> None:
    """Send every terminal consumer failure to the sink.

    Args:
        mq (MessageBroker): The broker, before connect().
        sink (DbDeadLetterSink): Where the dead event is stored.
    """
    mq.dead_letter(sink, max_attempts=3)
```

The sink is the **same** protocol the task path uses, so `DbDeadLetterSink`, the admin panel and `make_requeue_action` work unchanged — a dead task and a dead event on one screen.

The mapping is deliberate: `task_name` carries the **channel**, `task_id` the broker's message id, and `kwargs["body"]` the raw body.

!!! tip "Reported once, not per attempt"
    The sink fires once per message: on the [retry chain](#delayed-retry-performed-by-the-broker), on the delivery that exhausts `max_attempts`, read from the `x-death` header. Alerting on every attempt turns one bad message into a stream of alerts.

Without a retry chain, the first failure is already the last: `x-death` only grows when the message comes back to the same queue, and only the chain sends it back. So on a queue with a plain DLQ (`QueueSpec.consumer(..., dead_letter_exchange=...)`) or no dead-letter at all, `dead_letter()` calls the sink on the first failure, with `retries=0`, and the message goes on to the DLQ (or is dropped, with no dead-letter). Measured on RabbitMQ 4 with the default `max_attempts=3` and a handler that always raises: 1 delivery, 1 sink call, 1 message in the DLQ.

Kafka, NATS and Redis have no retry chain, so the sink is called on each failure. With `NACK_ON_ERROR` on RabbitMQ, Kafka or JetStream it is not called: the message comes back at once and no failure is the last. The exception is a quorum queue, which counts deliveries: from the second one on, it is called. Both cases changed in 1.14.0 ([Migration 1.14](../../migration/1-14.md#dead_letter-on-queues)).

## Delayed retry, performed by the broker

AMQP has no per-message delay. The portable way is a pair of queues: the main one sends the rejected message to a queue whose only job is to hold it, and that queue's TTL returns it to the main exchange when it expires.

```python
from pydantic import BaseModel

from tempest_fastapi_sdk.queue import (
    ConsumerRetryPolicy,
    MessageBroker,
    retry_queues,
)
from tempest_fastapi_sdk.tasks import DbDeadLetterSink

TOPOLOGY = retry_queues(
    "orders.paid",
    ConsumerRetryPolicy(max_attempts=3, delay_ms=30_000),
    retry_exchange="orders.retry",
    main_exchange="orders",
    dead_exchange="orders.dead",
)


class OrderPaid(BaseModel):
    """The consumed event."""

    order_id: str


def wire_retry(mq: MessageBroker, sink: DbDeadLetterSink) -> None:
    """Subscribe to the retry chain and send what spends its budget to the sink.

    Args:
        mq (MessageBroker): The broker, before connect().
        sink (DbDeadLetterSink): Where the dead event is stored.
    """
    mq.dead_letter(sink, max_attempts=3)

    @mq.on(TOPOLOGY)
    async def handle(event: OrderPaid) -> None:
        """Process the paid order; raising sends the message to the retry.

        Args:
            event (OrderPaid): The decoded event.
        """
```

`mq.on(TOPOLOGY)` subscribes to the main queue and registers the chain: `connect()` declares and binds the three queues before the subscribers start, and `dead_letter()` learns which `dead_exchange` to use. A process that only publishes, or that declares the topology outside the worker, calls `await mq.declare_retry_topology(TOPOLOGY)` after `connect()` — the same declaration, and idempotent.

!!! danger "Declaring without binding discards the message"
    Declaring the queues is not enough: each has to be **bound** to its exchange. Without the bindings, a rejected message is routed into an exchange with nothing behind it — and RabbitMQ drops it silently. Measured against a real broker: with the bindings the message comes back on schedule (1.5s gaps for a 1.5s TTL); without them it is delivered once and vanishes. `on(TOPOLOGY)` and `declare_retry_topology()` each do both.

The **broker** does the waiting, so a worker restart in the meantime changes nothing. The alternative is the `rabbitmq_delayed_message_exchange` plugin, simpler to declare and **requiring the plugin** — unavailable on several managed offerings, including the free CloudAMQP tier.

!!! warning "The topology alone retries forever"
    AMQP counts redeliveries in `x-death` but will not stop on its own. What enforces `max_attempts` is the `dead_letter()` middleware. Declaring the topology without installing the middleware yields infinite retries — which is why they are documented together.

On the delivery that spends the budget, the middleware **takes the message off the chain**: it publishes it to the `dead_exchange` under the channel's key, acknowledges the original and calls the sink once. Rejecting would not do — the main queue's dead-letter exchange is the retry queue, and the message would come back. What travels to the `.dead` queue: the body, `message_id`, `correlation_id`, `content_type`, `content_encoding`, `priority`, `timestamp`, `type`, `reply_to` and the headers, **with** `x-death` (the failure history, which `replay_dead_letters()` strips when it returns the message).

Measured on RabbitMQ 4 with `ConsumerRetryPolicy(max_attempts=2, delay_ms=200)` and a handler that always raises: the handler runs twice, the sink is called once and the `.dead` queue receives one message, its `x-death` recording one rejection on the main queue. Without this fix (#1026, measured on `main` on 2026-12-06), the same message was delivered 13 times in 2.5 s, the sink called 12 times, and the `.dead` queue stayed empty.

!!! warning "Subscribe to `TOPOLOGY`, not `TOPOLOGY.main`"
    Subscribed to the main queue alone, the broker does not know the chain and has nowhere to send the spent message: it rejects, and the message goes back to the retry queue. Measured on RabbitMQ 4 with the chain declared by another process, `max_attempts=2` and a 200 ms retry: 13 deliveries and 12 sink calls in 2.5 s, `.dead` empty — and one warning in the log per queue, naming the queue and the way out. On a queue with a dead-letter exchange and no `DeadLetterSpec.queue`, the broker cannot tell a plain DLQ from a chain it never saw, so it counts the budget and warns instead of guessing.

??? info "How `x-death` is read (and why the `expired` entry does not count)"
    RabbitMQ keeps **one entry per (queue, reason) pair**, and the retry chain dead-letters twice per round: `rejected` out of the main queue, and `expired` out of the waiting queue when its TTL fires. Summing every entry advances the counter by two per retry — with `max_attempts=3` the message was dropped after **two** runs. `delivery_attempt()` counts only failed deliveries, skipping `expired`.

## Metrics

```python
from tempest_fastapi_sdk.queue import MessageBroker, QueueMetrics


def wire_metrics(mq: MessageBroker) -> None:
    """Publish consume counts and durations on the shared /metrics.

    Args:
        mq (MessageBroker): The broker, before connect().
    """
    mq.enable_metrics(QueueMetrics())
```

Produces `queue_messages_total{channel,status}` and `queue_message_duration_seconds{channel}`. On the Redis transport the channel is `raw_message["channel"]` (pub/sub, list or stream); on a pattern subscription it is the subscribed pattern (`orders.*`), not the concrete channel, so all of them share one series. On RabbitMQ the channel is the name of the queue the subscriber declared, not the message's routing key: behind a `topic` or `headers` exchange, `orders.created.0`, `.1` and `.2` through the `orders.created.*` binding are one series (`tests/queue/test_rabbit_channel.py`). Without it the consumer failure rate is invisible — the message is rejected, the broker discards it, and nothing counts.

`status` is `ok`, `error`, `duplicate` or `cancelled`. `duplicate` is a copy that waited for the first delivery and was skipped: its own label, so that deduplication doing its job does not inflate the error rate an alert is built on. Call `enable_metrics()` before `deduplicate()`, or the skipped copy is not counted. `cancelled` is a handler interrupted by the shutdown.

### Time between publish and consume

Use this to know how long a message waited before its handler started. Every `MessageBroker.publish` (and every `Publisher`) on a transport whose publish takes headers writes the `x-published-at` header (`PUBLISHED_AT_HEADER`) with the epoch second of the send, replacing a value you passed. With `measure_lag=True`, the consumer records the difference into `queue_message_lag_seconds{channel}`:

```python
from tempest_fastapi_sdk.metrics import RecordingSink
from tempest_fastapi_sdk.queue import MessageBroker, QueueMetrics


def wire_lag(mq: MessageBroker, sink: RecordingSink) -> None:
    """Publish the publish-to-consume wait, plus counts and durations.

    Args:
        mq (MessageBroker): The broker, before connect().
        sink (RecordingSink): Extra destination for the measurements.
    """
    mq.enable_metrics(QueueMetrics(sink=sink, measure_lag=True))
```

With `sink=`, each handler run also goes to the key `queue.<channel>` (milliseconds, outcome from the exception; a copy skipped by deduplication is left out) and each wait to `queue.lag_ms` with label `channel`; with `prometheus=False`, to the sink only. A message published by another path arrives without the header and records no wait. A message that went through the retry queue keeps its header, so its wait includes the retry delay. Both sides read the wall clock: skew between the machines goes into the number, and a negative difference becomes `0`.


## Prefetch — how many messages stay in flight

Uncapped, the broker delivers as fast as the consumer acks. Three consequences, all in production: a slow handler accumulates messages in process memory; the first replica to connect takes the batch and its siblings sit idle; and the unacked backlog is held in RAM until the pod is OOM-killed and the whole lot is redelivered.

```python
from tempest_fastapi_sdk.queue import MessageBroker

mq = MessageBroker.rabbitmq("amqp://guest:guest@localhost:5672/", prefetch=32)


@mq.on("reports.generate", prefetch=1)
async def generate(request: dict[str, str]) -> None:
    """Heavy handler: a low cap, without throttling its neighbours."""
```

The broker value applies to the connection; the consumer value overrides it for that consumer alone.

On the class path the knob is the same one, at three heights —
constructor, class and method:

```python
from tempest_fastapi_sdk.queue import Consumer, subscribe

from src.queue import OrderPaid, mq


class ReportsConsumer(Consumer):
    prefetch = 32                       # every binding this class declares

    @subscribe("reports.generate", prefetch=1)
    async def generate(self, event: OrderPaid) -> None:
        """Heavy handler: the method's cap beats the class's."""


class OrderPaidConsumer(Consumer):
    async def handle(self, message: OrderPaid) -> None: ...


mq.register(ReportsConsumer())
mq.register(OrderPaidConsumer(channel="orders.paid", schema=OrderPaid, prefetch=8))
```

!!! note "Why `prefetch` is a named parameter rather than one more `**options`"
    FastStream has no `prefetch` keyword — it carries `basic.qos` on a
    `Channel` object. Forwarding the raw word raises
    `TypeError: RabbitRegistrator.subscriber() got an unexpected keyword
    argument 'prefetch'`, which is exactly what the class path did until
    v0.209.0. Naming the parameter is what allows the translation — and
    what the type checker sees.

!!! warning "There is no good default I could guess"
    Without `prefetch=`, consumption is **uncapped** (the default is `None`) — the SDK exposes the knob, it does not pick the value. Too small serializes consumption and destroys throughput; too large recreates the problem. The right number depends on your handler's latency, and fixing one without measuring would repeat the mistake `DEFAULT_INTRA_OP_THREADS` made in modelops before it was re-justified. Measure with a known-latency consumer before choosing.

!!! info "Prefetch is not handler concurrency"
    Prefetch caps how many messages the **broker delivers** unacked. How many coroutines run at once is a separate decision. Confusing the two is common: `prefetch=1` does not serialize the handler if the handler itself fans out.

!!! check "Publisher confirms are already on"
    FastStream's `Channel` defaults to `publisher_confirms=True`, so a publish lost to a broker restart is not silent. Pinned by a test.

## Consume-side idempotency

Delivery is at-least-once: worker restart, nack with requeue, an ack lost to the network. Redelivery is not a rare case, it is the normal mode.

```python
from tempest_fastapi_sdk.queue import MessageBroker, RedisDedupStore


def wire_dedup(mq: MessageBroker, redis: object) -> None:
    """Run each message id at most once.

    Args:
        mq (MessageBroker): The broker, before connect().
        redis (object): An async Redis client.
    """
    mq.deduplicate(RedisDedupStore(redis), ttl_seconds=86_400)
```

`publish()` now generates a `message_id` when you do not pass one — without a stable id there is no key to deduplicate on, and a redelivery is indistinguishable from a new event.

**Two-phase** marking: the first delivery marks `in_flight` and runs; success marks `done` and the next one is skipped; **a failure releases the key**, so a retry actually retries. Without that third part, trading "processed twice" for "processed never" would be worse than the original problem.

!!! danger "This is not exactly-once — nothing here is"
    The mark and the handler's effect are not atomic. A crash between them leaves an `in_flight` key that expires, and the message runs again. This is at-least-once with a much smaller window, not exactly-once.

!!! tip "When the database already solves it, use the database"
    If the handler's effect is a row keyed by something the domain owns, `INSERT ... ON CONFLICT DO NOTHING` is idempotent with **no extra moving part** — no TTL to tune, no second store to operate. This middleware is for effects that are not rows: an email, a third-party call, a downstream publish.

!!! warning "A concurrent delivery waits for the first (changed in 1.14.0)"
    If another worker holds the claim, the copy waits for the outcome: it is skipped if the first ends well, and runs if it fails. While it waits, it takes a place in the `prefetch`. Acknowledging right away would be dangerous: the in-flight worker may still fail, and the copy that could have retried would be gone.

    The claim lasts `claim_ttl_seconds` (60 s) and the worker renews it while the handler runs. Up to 1.13.0 the copy raised `ConcurrentDeliveryError`, and a store of yours without the `renew()` method still does. **When upgrading, change the store's `prefix`**: see [Migration 1.14](../../migration/1-14.md#deduplication-the-copy-waits).

!!! info "The key is per subscriber, not just the id"
    Every copy of a fan-out carries the same `message_id`. So the claim key is `<subscriber>|<id>`, where the subscriber is the queue (and exchange) on RabbitMQ, topic + `group_id` on Kafka, subject + queue group on NATS and channel + stream group on Redis. Each queue bound to an exchange and each consumer group runs its copy once; a redelivery to the same subscriber is still skipped, and competing replicas of one queue share the key. Up to 1.6.1 the key was the bare id, and on a fan-out the first subscriber to finish made every other one skip the message silently (`tests/queue/test_dedup_scope.py`). `mq.deduplicate(store, per_consumer=False)` restores the old key, for when no two subscribers are meant to see the same message.

!!! note "`MemoryDedupStore` in tests and on a single replica"
    Message ids are unique by design, so almost no mark is read twice. Every 1000 operations `MemoryDedupStore` drops every expired mark, keeping the table at the marks still inside their TTL. `MemoryDedupStore(max_entries=50_000)` sets a hard ceiling: with the table full, expired marks go first and then the mark written longest ago — a redelivery of that message is treated as new and runs the handler again.

## Tracing and request id across the queue

The request opens a trace, publishes an event and answers 201 — and the consumer that charges the card, writes the ledger and sends the mail showed up as **three orphan traces**, with no parent and no relation to each other.

```python
from tempest_fastapi_sdk.queue import MessageBroker


def wire_tracing(mq: MessageBroker) -> None:
    """Open a span per consumed message, linked to the publish.

    Args:
        mq (MessageBroker): The broker, before connect().
    """
    mq.enable_tracing()
```

`publish()` already injects the `traceparent` and the current **request id** into the headers; `enable_tracing()` is the other half.

!!! info "Link, not child"
    The consumer's span references the publish as a **link**, not as a parent. The semantic conventions recommend that for asynchronous consumption, and the reason is practical: the consumer may run minutes later, and a child span of that duration would stretch the request's trace and make its latency unreadable.

!!! tip "The request id is worth more than the span day to day"
    `RequestIDMiddleware` already puts the id on every HTTP log line. The worker now adopts the publisher's id while processing, so `grep` alone correlates request and consumption — without opening Jaeger.

Without the `[otel]` extra all of this is a no-op; request-id propagation works either way, because it does not depend on OpenTelemetry.
