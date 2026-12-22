"""``MessageBroker`` — a typed, transport-agnostic facade over FastStream.

FastStream is powerful but its API changes shape with the transport:
you subscribe with ``@broker.subscriber("q")`` and publish with
``broker.publish(msg, queue="q")`` on RabbitMQ, ``topic=`` on Kafka,
``subject=`` on NATS. :class:`MessageBroker` hides all of that behind a
single mental model — a **channel** (a plain string) you publish to and
subscribe on — so application code reads the same regardless of the
transport underneath.

You never import ``faststream`` in application code: pick the transport
with a constructor (:meth:`MessageBroker.rabbitmq`, :meth:`redis`,
:meth:`kafka`, :meth:`nats`), declare consumers with :meth:`on`, and
publish with :meth:`publish`. The raw broker stays reachable at
:attr:`broker` for the rare case the facade doesn't cover.
"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, cast
from uuid import uuid4

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
from tempest_fastapi_sdk.queue._broker_constructors import _BrokerConstructorsMixin
from tempest_fastapi_sdk.queue._broker_reliability import _BrokerReliabilityMixin
from tempest_fastapi_sdk.queue._broker_support import (
    _NO_PREFETCH_TRANSPORTS,
    _effective_ack_policy,
    _kafka_consumer_options,
    _publish_accepts,
    _routing_key,
    _schema_entry,
    _subscriber_ack_policy,
    _with_prefetch,
)
from tempest_fastapi_sdk.queue._broker_support import (
    DEAD_LETTER_ACK_POLICIES as DEAD_LETTER_ACK_POLICIES,
)
from tempest_fastapi_sdk.queue.dedup import (
    DEFAULT_DEDUP_TTL_SECONDS,
    MESSAGE_ID_HEADER,
    make_dedup_middleware,
)
from tempest_fastapi_sdk.queue.publisher import Publisher
from tempest_fastapi_sdk.queue.reliability import PUBLISHED_AT_HEADER, RetryTopology
from tempest_fastapi_sdk.queue.topology import (
    ExchangeSpec,
    OffsetResetEnum,
    QueueSpec,
    TransportEnum,
    UnsupportedTopologyError,
    channel_name,
    detect_transport,
    resolve_channel,
    to_rabbit_exchange,
)
from tempest_fastapi_sdk.queue.tracing import inject_context, make_tracing_middleware

if TYPE_CHECKING:
    from faststream import AckPolicy
    from faststream.broker.core.usecase import BrokerUsecase

    from tempest_fastapi_sdk.queue.consumer import Consumer
    from tempest_fastapi_sdk.queue.dedup import DedupStore
    from tempest_fastapi_sdk.queue.reliability import QueueMetrics

Handler = TypeVar("Handler", bound=Callable[..., Awaitable[Any]])
"""A message handler — an async callable taking the decoded message."""

PublisherT = TypeVar("PublisherT", bound=Publisher[Any])
"""A :class:`~tempest_fastapi_sdk.queue.Publisher` subclass being bound."""

type PublishResult = object
"""Transport-specific confirmation returned by ``publish`` (or ``None``).

Each FastStream transport returns its own confirmation type (AMQP
``ConfirmationFrameType | None``, Kafka ``RecordMetadata`` or future,
NATS ``PubAck | None``, Redis ``int | bytes``).
"""


class QueuePublisher(Protocol):
    """Minimal surface of a publisher from :meth:`MessageBroker.publisher`."""

    def publish(self, message: object, /, **kwargs: Any) -> Awaitable[PublishResult]:
        """Publish ``message`` through the bound channel."""
        ...


class MessageBroker(
    _BrokerConstructorsMixin,
    _BrokerReliabilityMixin,
    LifespanDependencyMixin["MessageBroker"],
):
    """Typed, transport-agnostic publish/subscribe over FastStream.

    A **message broker** is for event-driven fan-out between services or
    workers: a producer :meth:`publish`-es an event to a **channel** and
    every consumer subscribed to that channel (via :meth:`on`) receives
    it. Delivery is at-least-once, so handlers should be idempotent.

    Pick the transport with a constructor rather than importing
    FastStream yourself::

        from pydantic import BaseModel
        from tempest_fastapi_sdk.queue import MessageBroker

        mq = MessageBroker.rabbitmq("amqp://guest:guest@localhost:5672/")

        class OrderPaid(BaseModel):
            order_id: str

        @mq.on("orders.paid")
        async def handle(event: OrderPaid) -> None:
            await mark_paid(event.order_id)

        # FastAPI lifespan
        await mq.connect()
        await mq.publish("orders.paid", OrderPaid(order_id="abc"))
        await mq.disconnect()

    The handler's type hint (``event: OrderPaid``) drives decoding:
    FastStream validates the inbound payload into that Pydantic model
    before your function runs, so a malformed message never reaches your
    code. :meth:`publish` accepts a Pydantic model, a ``dict``, ``str``
    or ``bytes`` — models are serialized to JSON automatically.

    Attributes:
        broker (BrokerUsecase[Any, Any]): The underlying FastStream
            broker — the escape hatch for transport features the facade
            doesn't wrap.
    """

    def __init__(
        self,
        broker: BrokerUsecase[Any, Any],
        *,
        declare_topology: bool = True,
    ) -> None:
        """Wrap an already-constructed FastStream broker.

        Prefer the transport constructors (:meth:`rabbitmq`, :meth:`redis`,
        :meth:`kafka`, :meth:`nats`); use this directly only to inject a
        pre-configured or custom broker (e.g. a test broker).

        Args:
            broker (BrokerUsecase[Any, Any]): A FastStream broker.
            declare_topology (bool): Whether :meth:`connect` declares the
                dead-letter exchanges named by the registered
                :class:`~tempest_fastapi_sdk.queue.QueueSpec`. ``True``
                makes a spec work with no infrastructure step, which is
                what a small team wants. Set it to ``False`` where the
                broker is managed and the application has no permission
                to declare — the exchanges then have to exist already,
                and a missing one fails at subscribe time.
        """
        self.broker: BrokerUsecase[Any, Any] = broker
        self._started: bool = False
        self._declare_topology: bool = declare_topology
        self._specs: dict[str, QueueSpec] = {}
        self._declared_exchanges: set[str] = set()
        self._retry_chains: dict[str, RetryTopology] = {}
        self._unchained_warned: set[str] = set()

    @property
    def transport(self) -> TransportEnum:
        """Return which transport this facade is wrapping.

        Read from the broker class at call time, so it is correct for an
        injected broker as well as for one built by a constructor.

        Returns:
            TransportEnum: The detected transport.
        """
        return detect_transport(self.broker)

    def _bind(self, channel: str | QueueSpec) -> Any:
        """Record a spec and translate the channel for this transport.

        Args:
            channel (str | QueueSpec): A bare channel or a full spec.

        Returns:
            Any: What FastStream expects for this transport.

        Raises:
            UnsupportedTopologyError: When the spec sets a field the
                transport cannot honor.
        """
        resolved = resolve_channel(channel, self.transport)
        if isinstance(channel, QueueSpec):
            self._specs[channel.name] = channel
        return resolved

    def _subscriber_options(
        self,
        channel: str | QueueSpec,
        options: dict[str, Any],
    ) -> dict[str, Any]:
        """Add the exchange a bound spec subscribes through.

        FastStream binds a ``RabbitQueue`` carrying a ``routing_key`` only
        when the subscriber (or publisher) is also handed the exchange; the
        queue on its own is declared on the default exchange and receives
        nothing published to the shared one.

        Args:
            channel (str | QueueSpec): The channel being bound.
            options (dict[str, Any]): The subscriber options assembled so
                far, mutated in place.

        Returns:
            dict[str, Any]: The same mapping.

        Raises:
            ValueError: When the spec carries a binding and ``exchange=``
                is passed as well — two exchanges for one queue is a
                contradiction, not an override.
        """
        if not isinstance(channel, QueueSpec) or channel.binding is None:
            return options
        if "exchange" in options:
            raise ValueError(
                f"QueueSpec({channel.name!r}) is bound to exchange "
                f"{channel.binding.exchange.name!r}; drop the exchange= "
                "option, or the binding.",
            )
        if self.transport is TransportEnum.RABBITMQ:
            options["exchange"] = to_rabbit_exchange(channel.binding.exchange)
        return options

    def _consumer_options(
        self,
        channel: str | QueueSpec,
        options: dict[str, Any],
        *,
        prefetch: int | None,
        ack_policy: AckPolicy | None,
        group_id: str | None,
        auto_offset_reset: OffsetResetEnum | str | None,
    ) -> dict[str, Any]:
        """Assemble the subscriber options :meth:`on` and :meth:`register` pass.

        One path for both, so the decorator and the class-based consumer
        cannot drift apart in what they accept or refuse.

        Args:
            channel (str | QueueSpec): The channel being subscribed.
            options (dict[str, Any]): Transport options the caller passed,
                mutated in place.
            prefetch (int | None): See :meth:`on`.
            ack_policy (AckPolicy | None): See :meth:`on`.
            group_id (str | None): See :meth:`on`.
            auto_offset_reset (OffsetResetEnum | str | None): See :meth:`on`.

        Returns:
            dict[str, Any]: The same mapping.

        Raises:
            UnsupportedTopologyError: When ``prefetch`` is set on Kafka,
                NATS or Redis, or a Kafka-only knob on another transport.
            ValueError: When the ack policy contradicts the spec's
                dead-letter exchange, or commits on Kafka without a group.
        """
        transport = self.transport
        resolved_policy = _subscriber_ack_policy(channel, ack_policy, transport)
        if resolved_policy is not None:
            options["ack_policy"] = resolved_policy
        if prefetch is not None and transport in _NO_PREFETCH_TRANSPORTS:
            raise UnsupportedTopologyError(
                f"Consumer of {channel_name(channel)!r} sets prefetch, which "
                f"the {transport.value} transport cannot express: it is "
                "AMQP's basic.qos.",
            )
        _with_prefetch(options, prefetch, "channel")
        _kafka_consumer_options(
            channel,
            options,
            transport=transport,
            effective_ack_policy=_effective_ack_policy(self.broker, resolved_policy),
            group_id=group_id,
            auto_offset_reset=auto_offset_reset,
        )
        return self._subscriber_options(channel, options)

    @property
    def specs(self) -> dict[str, QueueSpec]:
        """Return the topology declared through this broker, by channel.

        Returns:
            dict[str, QueueSpec]: A copy, so callers cannot mutate the
            registry the declaration step reads.
        """
        return dict(self._specs)

    # ------------------------------------------------------------------
    # Publish / subscribe
    # ------------------------------------------------------------------

    def on(
        self,
        channel: str | QueueSpec | RetryTopology,
        /,
        *,
        prefetch: int | None = None,
        ack_policy: AckPolicy | None = None,
        group_id: str | None = None,
        auto_offset_reset: OffsetResetEnum | str | None = None,
        **options: Any,
    ) -> Callable[[Handler], Handler]:
        """Register the decorated async function as a consumer of ``channel``.

        The handler's parameter type hint drives decoding — annotate it
        with a Pydantic model and FastStream validates every inbound
        message into that model before the handler runs::

            @mq.on("orders.paid")
            async def handle(event: OrderPaid) -> None:
                ...

        Args:
            channel (str | QueueSpec | RetryTopology): The logical channel
                to subscribe to. Maps to a queue (RabbitMQ), topic (Kafka),
                subject (NATS) or channel (Redis) under the hood. A spec
                with a :class:`~tempest_fastapi_sdk.queue.ExchangeBinding`
                (see :meth:`QueueSpec.consumer
                <tempest_fastapi_sdk.queue.QueueSpec.consumer>`) declares
                its exchange and binds the queue to it. A
                :class:`~tempest_fastapi_sdk.queue.RetryTopology` subscribes
                to its ``main`` queue and registers the chain, so
                :meth:`connect` declares and binds it and
                :meth:`dead_letter` moves the message that spends its budget
                to the ``dead`` queue — no :meth:`declare_retry_topology`
                call needed in the worker. RabbitMQ only.
            prefetch (int | None): Caps how many unacknowledged
                messages the broker pushes to **this consumer**,
                overriding the connection-wide cap set on
                :meth:`rabbitmq`. RabbitMQ only: raises on Kafka, NATS and
                Redis.
            ack_policy (AckPolicy | None): FastStream's ack policy for this
                consumer. ``None`` keeps FastStream's choice, except on a
                spec with a dead-letter exchange, where it is pinned to
                ``REJECT_ON_ERROR`` so a raising handler's message reaches
                the dead-letter queue — no ``faststream`` import needed.
                On Kafka the policy is the **commit** behavior: ``None``
                is FastStream's ``ACK_FIRST``, offsets auto-committed on a
                timer whatever the handler did; ``ACK`` commits after the
                handler, also when it raised; ``NACK_ON_ERROR`` seeks back
                to the failed record so it is read again. Any policy but
                ``ACK_FIRST`` needs ``group_id``.
            group_id (str | None): Kafka consumer group. Consumers sharing
                it split the topic's partitions — each record goes to one
                of them; every distinct group gets its own copy. Kafka
                only.
            auto_offset_reset (OffsetResetEnum | str | None): Where the group
                starts when it has no committed offset. A member or its
                value (``"earliest"``, what FastStream's own keyword
                takes); an unknown value raises ``ValueError``. ``None``
                keeps Kafka's ``LATEST``. Kafka only.
            **options (Any): Extra transport-specific subscriber options
                forwarded to FastStream (e.g. ``exchange=`` on RabbitMQ).

        Returns:
            Callable[[Handler], Handler]: The subscriber decorator.

        Raises:
            ValueError: When the spec has a dead-letter exchange and
                ``ack_policy`` is ``ACK``, ``ACK_FIRST`` or
                ``NACK_ON_ERROR``, none of which ever dead-letters; or, on
                Kafka, when the ack policy commits and no ``group_id`` is
                set.
            UnsupportedTopologyError: When ``prefetch`` is set on a
                transport without it, or ``group_id`` /
                ``auto_offset_reset`` on one other than Kafka.
            NotImplementedError: When ``channel`` is a
                :class:`~tempest_fastapi_sdk.queue.RetryTopology` on a
                transport without exchanges.
        """
        if isinstance(channel, RetryTopology):
            self._require_exchanges()
            self._retry_chains[channel.main.name] = channel
            channel = channel.main
        self._consumer_options(
            channel,
            options,
            prefetch=prefetch,
            ack_policy=ack_policy,
            group_id=group_id,
            auto_offset_reset=auto_offset_reset,
        )
        bound = self._bind(channel)
        return cast(
            "Callable[[Handler], Handler]",
            self.broker.subscriber(bound, **options),
        )

    async def publish(
        self,
        channel: str | QueueSpec,
        message: object,
        *,
        exchange: ExchangeSpec | str | None = None,
        key: str | bytes | None = None,
        message_id: str | None = None,
        **options: Any,
    ) -> PublishResult:
        """Publish ``message`` to ``channel``.

        Args:
            channel (str | QueueSpec): The destination channel, or the
                :class:`~tempest_fastapi_sdk.queue.QueueSpec` declaring
                it. Publishing only needs the name, so a spec here is
                accepted for symmetry with :meth:`on` — the topology is
                applied where the queue is declared, not per message.
                With ``exchange``, the channel is the **routing key**: a
                bare string as given, or the event key of a spec's
                :class:`~tempest_fastapi_sdk.queue.ExchangeBinding` (not
                the queue name, which no binding routes by).
            message (object): The payload. A Pydantic model or ``dict`` is
                serialized to JSON; ``str`` / ``bytes`` are sent as-is.
            exchange (ExchangeSpec | str | None): Publish to this exchange
                instead of straight to the queue named ``channel``, so
                every queue bound under that key gets a copy. An
                :class:`~tempest_fastapi_sdk.queue.ExchangeSpec` is
                declared on the first publish to it and not again until
                :meth:`disconnect`; publishing to an exchange that does not exist is
                an AMQP channel error, so a relay that runs before any
                consumer would otherwise depend on someone else having
                declared it. A bare name is passed through **undeclared**
                — the exchange already exists (``amq.topic``, or one the
                infrastructure owns) and its type is not ours to assert.
                RabbitMQ only.
            key (str | bytes | None): Kafka record key. Records with the
                same key go to the same partition, so a consumer reads
                them in the order they were written; ``None`` lets the
                producer spread records over the partitions. A ``str`` is
                encoded as UTF-8 (``aiokafka`` takes bytes only and raises
                ``TypeError`` on a ``str``). Kafka only.
            message_id (str | None): The id :meth:`deduplicate` keys on.
                ``None`` fills a fresh UUID — without a stable id there is
                no key to work from, and a redelivery is
                indistinguishable from a new event. Pass your own to key
                deduplication on something the domain owns. On a
                transport whose publish has no ``message_id`` (Kafka,
                NATS, Redis) it travels in the
                :data:`~tempest_fastapi_sdk.queue.dedup.MESSAGE_ID_HEADER`
                header instead, overriding a header of that name in
                ``headers=``.
            **options (Any): Extra transport-specific publish options
                forwarded to FastStream (e.g. ``headers=``,
                ``correlation_id=``). On a transport whose publish takes
                headers, the
                :data:`~tempest_fastapi_sdk.queue.PUBLISHED_AT_HEADER` is
                set to the current epoch second, replacing a value passed
                here, for :class:`~tempest_fastapi_sdk.queue.QueueMetrics`
                to measure the publish-to-consume lag.

        Returns:
            PublishResult: Whatever the transport's publish returns (often
            ``None``; AMQP returns a confirmation when publisher confirms
            are on).

        Raises:
            RuntimeError: When :meth:`connect` has not been called yet.
            UnsupportedTopologyError: When ``exchange`` is given on a
                transport without exchanges, or ``key`` on one other than
                Kafka.
            ValueError: When ``exchange`` comes with a ``routing_key=``
                option, which would contradict the channel.
        """
        if not self._started:
            raise RuntimeError(
                "MessageBroker.connect() must be called before publishing.",
            )
        if key is not None:
            if self.transport is not TransportEnum.KAFKA:
                raise UnsupportedTopologyError(
                    f"publish(key=...) picks a Kafka partition; the "
                    f"{self.transport.value} transport has none.",
                )
            options["key"] = key.encode() if isinstance(key, str) else key
        publish = self.broker.publish
        if _publish_accepts(publish, "message_id"):
            options["message_id"] = message_id or str(uuid4())
        elif _publish_accepts(publish, "headers"):
            headers = dict(options.get("headers") or {})
            if message_id:
                headers[MESSAGE_ID_HEADER] = message_id
            else:
                headers.setdefault(MESSAGE_ID_HEADER, str(uuid4()))
            options["headers"] = headers
        elif message_id is not None:
            options["message_id"] = message_id
        if _publish_accepts(publish, "headers"):
            headers = inject_context(dict(options.get("headers") or {}))
            headers[PUBLISHED_AT_HEADER] = f"{time.time():.6f}"
            options["headers"] = headers
        if exchange is None:
            result: PublishResult = await self.broker.publish(
                message, channel_name(channel), **options
            )
            return result
        if self.transport is not TransportEnum.RABBITMQ:
            raise UnsupportedTopologyError(
                f"publish(exchange=...) needs AMQP exchanges; the "
                f"{self.transport.value} transport has none.",
            )
        if "routing_key" in options:
            raise ValueError(
                "publish(exchange=...) takes the routing key from the "
                "channel; drop the routing_key= option.",
            )
        if isinstance(exchange, ExchangeSpec):
            await self._declare_exchange_once(exchange)
            target: Any = to_rabbit_exchange(exchange)
        else:
            target = exchange
        exchange_result: PublishResult = await self.broker.publish(
            message,
            exchange=target,
            routing_key=_routing_key(channel),
            **options,
        )
        return exchange_result

    def deduplicate(
        self,
        store: DedupStore,
        *,
        ttl_seconds: int = DEFAULT_DEDUP_TTL_SECONDS,
        per_consumer: bool = True,
    ) -> None:
        """Run each message id at most once, across redeliveries.

        The transport is at-least-once: a restart, a requeue or a lost
        ack all redeliver. This claims the id before the handler runs and
        marks it done after, so the second delivery is skipped.

        **Not exactly-once.** The mark and the handler's effect are not
        atomic; a crash between them leaves a claim that expires and the
        message runs again. When the effect is a row keyed by something
        the domain owns, an ``INSERT ... ON CONFLICT DO NOTHING`` is
        idempotent with no extra moving part and is the better answer.

        Call it **before** :meth:`connect`.

        Args:
            store (DedupStore): A
                :class:`~tempest_fastapi_sdk.queue.DedupStore` —
                ``MemoryDedupStore`` for a single replica,
                ``RedisDedupStore`` for more than one.
            ttl_seconds (int): How long an id is remembered. Must outlive
                the retry topology's total delay, or the last retry runs
                as if the message were new.
            per_consumer (bool): Key each claim on the consuming
                subscriber (queue, topic + ``group_id``, subject + queue
                group, channel + stream group) as well as the message id,
                so every queue of a fan-out and every consumer group runs
                its copy once. ``False`` keys on the bare id: one id runs
                once across every subscriber sharing ``store``, which
                silently drops the copies of a fan-out.
        """
        self.broker.add_middleware(
            make_dedup_middleware(
                store,
                ttl_seconds=ttl_seconds,
                per_consumer=per_consumer,
            ),
        )

    def enable_tracing(self) -> None:
        """Open a span per consumed message, linked to the publish.

        :meth:`publish` already injects the trace context and the current
        request id into the message headers; this is the other half —
        each consume runs inside a span carrying the messaging semantic
        conventions, **linked** to the publishing trace rather than
        parented by it, and with the publisher's request id restored so
        the worker's log lines carry it.

        A no-op without the ``[otel]`` extra, and non-recording when the
        extra is present but no provider was configured. Request-id
        propagation works either way.

        Call it **before** :meth:`connect`.
        """
        self.broker.add_middleware(make_tracing_middleware())

    def enable_metrics(self, metrics: QueueMetrics) -> None:
        """Publish consume counts and durations for every channel.

        Call it **before** :meth:`connect`.

        Args:
            metrics (QueueMetrics): A
                :class:`~tempest_fastapi_sdk.queue.QueueMetrics`.
        """
        self.broker.add_middleware(metrics.middleware())

    def register(self, consumer: Consumer) -> None:
        """Wire a class-based :class:`Consumer` onto this broker.

        Reads every binding the consumer declares (constructor form or
        grouped ``@subscribe`` methods — see
        :class:`~tempest_fastapi_sdk.queue.Consumer`) and subscribes each
        handler to its channel. When a binding carries an explicit
        ``schema`` (the constructor form), that model drives decoding;
        otherwise the handler's own type hint does.

        A binding's ``prefetch`` goes through the same translation
        :meth:`on` applies — FastStream carries the cap on a ``Channel``
        object and has no ``prefetch`` keyword, so forwarding it verbatim
        raises ``TypeError`` instead of capping anything.

        A binding's ``ack_policy``, ``group_id`` and ``auto_offset_reset``
        are resolved — and refused — exactly as :meth:`on` does it.

        Call it at import/startup time, before :meth:`connect`.

        Args:
            consumer (Consumer): The consumer instance to register.

        Raises:
            ValueError: When a spec with a dead-letter exchange is bound
                under an ack policy that never dead-letters, or a Kafka
                binding commits without a ``group_id``.
            UnsupportedTopologyError: When a binding sets a knob its
                transport cannot express.
        """
        for sub in consumer.subscriptions():
            bound = self._bind(sub.channel)
            options = self._consumer_options(
                sub.channel,
                dict(sub.options),
                prefetch=sub.prefetch,
                ack_policy=sub.ack_policy,
                group_id=sub.group_id,
                auto_offset_reset=sub.auto_offset_reset,
            )
            handler = (
                _schema_entry(sub.handler, sub.schema)
                if sub.schema is not None
                else sub.handler
            )
            self.broker.subscriber(bound, **options)(handler)

    def publisher(self, channel: str | QueueSpec, /, **options: Any) -> QueuePublisher:
        """Return a reusable publisher bound to ``channel``.

        Useful to declare a typed outbound endpoint once and call it
        many times, and so the channel shows up in FastStream's AsyncAPI
        docs. The returned object is called as ``await pub.publish(msg)``.

        Args:
            channel (str | QueueSpec): The destination channel.
            **options (Any): Extra transport-specific publisher options.

        Returns:
            QueuePublisher: A FastStream publisher object bound to
            ``channel``.
        """
        bound = self._bind(channel)
        return cast(
            "QueuePublisher",
            self.broker.publisher(
                bound,
                **self._subscriber_options(channel, dict(options)),
            ),
        )

    def publisher_for(
        self,
        publisher: type[PublisherT],
        *,
        channel: str | QueueSpec | None = None,
        schema: type | None = None,
        **options: Any,
    ) -> PublisherT:
        """Bind a class-based :class:`Publisher` to this broker.

        The publish-side counterpart of :meth:`register`, and the reason
        it takes a class rather than an instance: a
        :class:`~tempest_fastapi_sdk.queue.Publisher` is useless until it
        has a broker, so constructing it separately would only create a
        window in which it exists and cannot publish.

        The declared channel goes through the same binding
        :meth:`on` uses, so a
        :class:`~tempest_fastapi_sdk.queue.QueueSpec` is validated against
        the transport **here**, at startup, and registered for
        :meth:`declare_topology`. Without that, a service that only
        publishes would name a dead-letter exchange nobody declares — and
        every rejected message on the consuming side would be dropped at
        routing time, silently.

        ``channel`` and ``schema`` are named rather than left to
        ``**options`` so the type checker sees them and a publish option
        that happens to share one of those names is not swallowed. They
        override whatever the class declares, which is what lets one
        ``Publisher`` subclass serve a channel only known at runtime —
        per tenant, per environment — without a subclass per value.

        Args:
            publisher (type[PublisherT]): The ``Publisher`` subclass.
            channel (str | QueueSpec | None): Overrides the class
                attribute. Required when the class declares none.
            schema (type | None): Overrides the class attribute.
            **options (Any): Default publish options for every message it
                sends.

        Returns:
            PublisherT: The bound instance.

        Raises:
            UnsupportedTopologyError: When the declared spec sets a field
                the transport cannot honor.
        """
        bound = publisher(self, channel=channel, schema=schema, **options)
        channel = bound.channel
        if channel is not None:
            self._bind(channel)
        return bound

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Start the broker so consumers and publishers go live.

        Idempotent — safe to call from the FastAPI lifespan and again
        elsewhere; extra calls are no-ops while the broker is alive.

        On RabbitMQ the connection is opened and :meth:`declare_topology`
        runs **before** the subscribers start. The other order left a
        window in which a consumer was already receiving and its
        dead-letter exchange did not exist yet: a message rejected in it
        was routed nowhere and dropped. A declaration the broker refuses
        (``PRECONDITION_FAILED`` on a queue that exists with other
        arguments) therefore surfaces before any consumer runs, and the
        connection opened for it is closed before the error propagates.
        """
        if self._started:
            return
        if self._declare_topology and self.transport is TransportEnum.RABBITMQ:
            await self.broker.connect()
            try:
                await self.declare_topology()
            except BaseException:
                await self.broker.stop()
                raise
        await self.broker.start()
        self._started = True

    async def disconnect(self) -> None:
        """Stop the broker and release its connections.

        Forgets which exchanges :meth:`publish` declared, so the next
        :meth:`connect` declares them again rather than trusting a
        connection that is gone.
        """
        if not self._started:
            return
        await self.broker.stop()
        self._started = False
        self._declared_exchanges.clear()

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[MessageBroker, None]:
        """Connect on entry, disconnect on exit, yielding this facade.

        In a FastAPI app, prefer :attr:`lifespan_dependency` (one lifespan).

        Yields:
            MessageBroker: This connected facade.
        """
        await self.connect()
        try:
            yield self
        finally:
            await self.disconnect()

    async def broker_dependency(self) -> AsyncIterator[MessageBroker]:
        """FastAPI ``Depends`` provider yielding this connected facade.

        Yields:
            MessageBroker: This facade.

        Raises:
            RuntimeError: When :meth:`connect` has not been called yet.
        """
        if not self._started:
            raise RuntimeError(
                "MessageBroker.connect() must be called before use.",
            )
        yield self

    @property
    def is_connected(self) -> bool:
        """Return ``True`` once :meth:`connect` has succeeded.

        Returns:
            bool: ``True`` while the broker is started.
        """
        return self._started

    async def health_check(self, timeout: float = 2.0) -> bool:
        """Report whether the broker connection is alive right now.

        Delegates to the FastStream broker's own ``ping(timeout)``, which
        every transport implements: RabbitMQ and NATS read the live
        connection state, Redis sends a ``PING`` and Kafka asks the
        cluster for its metadata. A connection that dropped after
        :meth:`connect` therefore reports ``False``. Before
        :meth:`connect` (or after :meth:`disconnect`) it returns
        ``False`` without touching the network. Wire it into a readiness
        probe with ``make_health_router(checks={"queue": mq.health_check})``;
        the default ``timeout`` stays below the router's per-check bound.

        Args:
            timeout (float): Seconds the ping may take before it gives up
                and reports ``False``.

        Returns:
            bool: ``True`` when the broker is started and its ping
            answered within ``timeout``.
        """
        if not self._started:
            return False
        return bool(await self.broker.ping(timeout=timeout))


__all__: list[str] = [
    "DEAD_LETTER_ACK_POLICIES",
    "MessageBroker",
    "PublishResult",
    "QueuePublisher",
]
