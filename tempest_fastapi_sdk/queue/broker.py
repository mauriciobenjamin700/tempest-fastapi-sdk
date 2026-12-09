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

import inspect
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Protocol, TypeVar, cast
from uuid import uuid4

from tempest_fastapi_sdk.core.lifespan import LifespanDependencyMixin
from tempest_fastapi_sdk.queue.dedup import (
    DEFAULT_DEDUP_TTL_SECONDS,
    MESSAGE_ID_HEADER,
    make_dedup_middleware,
)
from tempest_fastapi_sdk.queue.publisher import Publisher
from tempest_fastapi_sdk.queue.reliability import (
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_REPLAY_LIMIT,
    RetryTopology,
    delivery_attempt,
    make_dead_letter_middleware,
    replay_headers,
)
from tempest_fastapi_sdk.queue.topology import (
    QUEUE_TYPE_ARG,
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
    from faststream.message import StreamMessage

    from tempest_fastapi_sdk.queue.consumer import Consumer
    from tempest_fastapi_sdk.queue.dedup import DedupStore
    from tempest_fastapi_sdk.queue.reliability import QueueMetrics
    from tempest_fastapi_sdk.settings import KafkaSettings
    from tempest_fastapi_sdk.tasks.observability import DeadLetterSink

logger = logging.getLogger("tempest_fastapi_sdk.queue")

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


def _schema_entry(
    handler: Callable[[Any], Awaitable[Any]],
    schema: type,
) -> Callable[[Any], Awaitable[None]]:
    """Build a single-parameter subscriber that decodes into ``schema``.

    FastStream reads the handler signature to decode the payload. The
    constructor-form :class:`~tempest_fastapi_sdk.queue.Consumer` passes
    its schema explicitly, so we wrap the user's ``handle`` in a function
    whose one parameter is annotated with that schema — making the
    explicit schema the decoding contract, no annotation-sniffing.

    Args:
        handler (Callable[[Any], Awaitable[Any]]): The consumer's handler.
        schema (type): The Pydantic model to decode the payload into.

    Returns:
        Callable[[Any], Awaitable[None]]: The wrapped subscriber.
    """

    async def entry(message: object) -> None:
        await handler(message)

    entry.__annotations__ = {"message": schema, "return": None}
    return entry


def _require(module: str, extra: str) -> Any:
    """Import an optional FastStream backend or raise a helpful error.

    Args:
        module (str): The dotted module to import (e.g.
            ``"faststream.rabbit"``).
        extra (str): The pip extra that provides it (e.g. ``"queue"``, or
            ``"queue-kafka"`` for ``faststream.kafka``: ``[queue]``
            installs the RabbitMQ client only).

    Returns:
        Any: The imported module.

    Raises:
        ImportError: When the backend is not installed, with the exact
            install command to fix it.
    """
    import importlib

    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise ImportError(
            f"This transport requires the optional [{extra}] extra. "
            f"Install with: pip install tempest-fastapi-sdk[{extra}]",
        ) from exc


_PUBLISH_KEYWORDS: dict[tuple[Any, str], bool] = {}
"""Answers of :func:`_publish_accepts`, keyed by underlying function."""


def _publish_accepts(publish: Any, name: str) -> bool:
    """Whether a broker's ``publish`` takes ``name`` as a keyword.

    The facade adds keywords of its own — ``message_id`` for
    deduplication, ``headers`` for trace propagation — but FastStream's
    ``publish`` signature differs per transport and most of them take no
    ``**kwargs``. ``RedisBroker.publish`` has no ``message_id`` at all, so
    sending one unconditionally turns **every** publish on that transport
    into a ``TypeError``.

    The answer is cached on the **underlying function** rather than on the
    bound method, so every broker instance of a class shares one entry and
    a signature is introspected once per process instead of twice per
    published message — ``inspect.signature`` is far too expensive to sit
    on a hot publish path, and the warning below would otherwise be
    emitted per message rather than once.

    Args:
        publish (Any): The bound ``broker.publish``.
        name (str): The keyword the facade wants to add.

    Returns:
        bool: Whether it is safe to pass. A signature that cannot be
        introspected answers ``False``: dropping the keyword costs a
        feature (deduplication, or a trace link), while sending an
        unsupported one costs the publish itself.
    """
    key = (getattr(publish, "__func__", publish), name)
    cached = _PUBLISH_KEYWORDS.get(key)
    if cached is not None:
        return cached
    try:
        parameters = inspect.signature(publish).parameters
    except (TypeError, ValueError):
        logger.warning(
            "Could not introspect %s; not adding %r. Deduplication and "
            "trace propagation need it, so pass it explicitly if the "
            "transport supports it.",
            getattr(publish, "__qualname__", repr(publish)),
            name,
        )
        _PUBLISH_KEYWORDS[key] = False
        return False
    accepts = name in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    _PUBLISH_KEYWORDS[key] = accepts
    return accepts


def _with_prefetch(
    options: dict[str, Any],
    prefetch: Any,
    key: str,
) -> dict[str, Any]:
    """Put a RabbitMQ ``Channel`` carrying ``prefetch`` under ``key``.

    Prefetch is ``basic.qos`` and FastStream carries it on a ``Channel``
    object, not as a scalar keyword — so the facade's flat ``prefetch=``
    has to be translated. Kept as a function so the translation is
    testable without reaching into FastStream's private broker state,
    where the configured channel actually ends up.

    An explicit ``channel`` / ``default_channel`` always wins: silently
    rebuilding one the caller configured would drop everything else they
    set on it (publisher confirms, channel number, global QoS).

    Args:
        options (dict[str, Any]): The keyword arguments being assembled.
        prefetch (Any): The cap, or ``None`` to leave ``options`` alone.
        key (str): ``"default_channel"`` for the broker, ``"channel"``
            for a single subscriber.

    Returns:
        dict[str, Any]: The same mapping, mutated in place for the
        caller's convenience.

    Raises:
        ImportError: When the ``[queue]`` extra is not installed.
    """
    if prefetch is None or key in options:
        return options
    rabbit = _require("faststream.rabbit", "queue")
    options[key] = rabbit.Channel(prefetch_count=int(prefetch))
    return options


_NO_PREFETCH_TRANSPORTS: frozenset[TransportEnum] = frozenset(
    {TransportEnum.KAFKA, TransportEnum.NATS, TransportEnum.REDIS},
)
"""Transports known to have no ``basic.qos``.

A prefetch on them was forwarded as a RabbitMQ ``Channel`` and failed
inside FastStream instead of naming the knob. An unknown (injected or
test) broker is left alone.
"""

DEAD_LETTER_ACK_POLICIES: frozenset[str] = frozenset({"reject_on_error", "manual"})
"""``AckPolicy`` values a consumer with a dead-letter queue may run under.

RabbitMQ dead-letters a message on ``basic.reject``/``basic.nack`` with
``requeue=False``. ``REJECT_ON_ERROR`` does exactly that when the handler
raises; ``MANUAL`` leaves it to the handler. The other three never get a
failed message there: ``ACK`` and ``ACK_FIRST`` acknowledge it, and
``NACK_ON_ERROR`` requeues it, so it loops instead of dead-lettering.
"""


def _subscriber_ack_policy(
    channel: str | QueueSpec,
    ack_policy: AckPolicy | None,
    transport: TransportEnum,
) -> AckPolicy | None:
    """Pick the ack policy of a consumer, pinning it when it has a DLQ.

    FastStream 0.7.5 already defaults a RabbitMQ subscriber to
    ``REJECT_ON_ERROR`` (``faststream/rabbit/subscriber/config.py``), and
    ``tests/queue/test_fanout_live.py`` measures a raising handler's
    message landing in the dead-letter queue with no policy passed. The
    default still lives in FastStream and yields to a broker-wide
    ``ack_policy``, so a consumer whose spec declares a dead-letter
    exchange gets ``REJECT_ON_ERROR`` set on the subscriber itself: the
    queue the SDK declared keeps receiving whatever the broker is
    configured with, and the service never imports ``faststream`` for it
    (#642).

    Args:
        channel (str | QueueSpec): The channel being subscribed.
        ack_policy (AckPolicy | None): What the caller asked for.
        transport (TransportEnum): The broker's transport.

    Returns:
        AckPolicy | None: The policy to hand FastStream, or ``None`` to
        pass none.

    Raises:
        ValueError: When the spec has a dead-letter exchange and
            ``ack_policy`` is one under which no failed message reaches it
            (see :data:`DEAD_LETTER_ACK_POLICIES`).
    """
    has_dead_letter = (
        isinstance(channel, QueueSpec)
        and channel.dead_letter is not None
        and transport is TransportEnum.RABBITMQ
    )
    if not has_dead_letter:
        return ack_policy
    if ack_policy is None:
        from faststream import AckPolicy

        return AckPolicy.REJECT_ON_ERROR
    if ack_policy.value not in DEAD_LETTER_ACK_POLICIES:
        name = channel.name if isinstance(channel, QueueSpec) else channel
        raise ValueError(
            f"QueueSpec({name!r}) has a dead-letter exchange, but "
            f"ack_policy={ack_policy.name} never sends a failed message "
            "there; use REJECT_ON_ERROR (the default) or MANUAL.",
        )
    return ack_policy


def _effective_ack_policy(broker: Any, ack_policy: AckPolicy | None) -> Any:
    """Return the ack policy a subscriber will actually run under.

    Args:
        broker (Any): The FastStream broker, whose broker-wide
            ``ack_policy`` applies when the subscriber names none.
        ack_policy (AckPolicy | None): What the subscriber asked for.

    Returns:
        Any: ``ack_policy`` when set, else the broker-wide policy — which
        is FastStream's ``EMPTY`` sentinel (or ``None`` on a broker
        without that config) when nobody set one.
    """
    if ack_policy is not None:
        return ack_policy
    return getattr(getattr(broker, "config", None), "ack_policy", None)


def _kafka_consumer_options(
    channel: str | QueueSpec,
    options: dict[str, Any],
    *,
    transport: TransportEnum,
    effective_ack_policy: Any,
    group_id: str | None,
    auto_offset_reset: OffsetResetEnum | str | None,
) -> dict[str, Any]:
    """Add the consumer-group knobs of a Kafka subscriber, or refuse them.

    Args:
        channel (str | QueueSpec): The channel being subscribed.
        options (dict[str, Any]): The subscriber options, mutated in place.
        transport (TransportEnum): The broker's transport.
        effective_ack_policy (Any): The policy the subscriber runs under
            (see :func:`_effective_ack_policy`).
        group_id (str | None): The consumer group.
        auto_offset_reset (OffsetResetEnum | str | None): Where a group with no
            committed offset starts.

    Returns:
        dict[str, Any]: The same mapping.

    Raises:
        UnsupportedTopologyError: When ``group_id`` or
            ``auto_offset_reset`` is set on a transport other than Kafka,
            which has no consumer groups to honor them — dropping them
            would turn "one copy per group" into whatever that transport
            does by default.
        ValueError: On Kafka, when the ack policy commits offsets and no
            ``group_id`` is set. Kafka stores offsets per group, and
            ``aiokafka`` refuses the commit (``IllegalOperation('Requires
            group_id')``) on every message, after the handler already ran.
    """
    name = channel_name(channel)
    if transport is not TransportEnum.KAFKA:
        asked = [
            field
            for field, value in (
                ("group_id", group_id),
                ("auto_offset_reset", auto_offset_reset),
            )
            if value is not None
        ]
        if asked:
            raise UnsupportedTopologyError(
                f"Consumer of {name!r} sets {', '.join(asked)}, which the "
                f"{transport.value} transport cannot express: consumer "
                "groups and offsets are Kafka's.",
            )
        return options
    if group_id is not None:
        options["group_id"] = group_id
    if auto_offset_reset is not None:
        options["auto_offset_reset"] = OffsetResetEnum(auto_offset_reset).value
    from faststream import AckPolicy

    commits = isinstance(effective_ack_policy, AckPolicy) and (
        effective_ack_policy is not AckPolicy.ACK_FIRST
    )
    if commits and group_id is None:
        raise ValueError(
            f"Consumer of {name!r} runs under "
            f"ack_policy={effective_ack_policy.name}, which commits the "
            "offset after the handler, and Kafka commits only for a "
            "consumer group. Pass group_id=..., or leave ack_policy unset "
            "(ACK_FIRST: offsets auto-committed on a timer).",
        )
    return options


def _routing_key(channel: str | QueueSpec) -> str:
    """Return the key a publish to an exchange routes by.

    Args:
        channel (str | QueueSpec): A bare key, or a spec.

    Returns:
        str: The binding's event key for a bound spec — the queue name
        ``<consumer>.<channel>`` matches no binding, and a publish by it
        reaches nobody — otherwise the channel name.
    """
    if isinstance(channel, QueueSpec) and channel.binding is not None:
        return channel.binding.routing_key
    return channel_name(channel)


def _replay_route(
    source: QueueSpec | RetryTopology | str,
    into: str | None,
) -> tuple[str, str]:
    """Resolve where :meth:`MessageBroker.replay_dead_letters` reads and writes.

    Args:
        source (QueueSpec | RetryTopology | str): The replay source.
        into (str | None): The explicit destination, for a bare name.

    Returns:
        tuple[str, str]: ``(dead_letter_queue, origin_queue)``.

    Raises:
        ValueError: When the source and ``into`` disagree on who names
            the destination, or the spec names no dead-letter queue.
    """
    if isinstance(source, str):
        if into is None:
            raise ValueError(
                f"replay_dead_letters({source!r}) needs into=: a bare "
                "dead-letter queue does not say where its messages came from.",
            )
        return source, into
    if into is not None:
        raise ValueError(
            "into= is only for a bare queue name; the spec or topology "
            "already names the origin queue.",
        )
    if isinstance(source, RetryTopology):
        return source.dead.name, source.main.name
    if source.dead_letter is None or source.dead_letter.queue is None:
        raise ValueError(
            f"QueueSpec({source.name!r}) names no dead-letter queue to "
            "replay from; build it with QueueSpec.consumer(..., "
            "dead_letter_exchange=...) or set DeadLetterSpec.queue.",
        )
    return source.dead_letter.queue, source.name


async def _requeue(raw: Any) -> None:
    """Put a message back on the queue it was read from, best effort.

    Called while another exception is propagating, so a failure here is
    logged rather than raised: raising would replace the error that
    explains why the replay stopped. The broker requeues an unacked
    message by itself when the channel closes, so a lost ``nack`` delays
    the message rather than losing it.

    Args:
        raw (Any): The ``aio_pika`` incoming message.
    """
    try:
        await raw.nack(requeue=True)
    except Exception:
        logger.exception(
            "Could not requeue %s; the broker will on close", raw.message_id
        )


class MessageBroker(LifespanDependencyMixin["MessageBroker"]):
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
    # Transport constructors
    # ------------------------------------------------------------------

    @classmethod
    def rabbitmq(
        cls,
        url: str,
        *,
        declare_topology: bool = True,
        prefetch: int | None = None,
        **options: Any,
    ) -> MessageBroker:
        """Build a RabbitMQ-backed broker (``[queue]`` extra).

        Args:
            url (str): AMQP URL, e.g.
                ``"amqp://guest:guest@localhost:5672/"``.
            declare_topology (bool): See :meth:`__init__`.
            prefetch (int | None): Caps how many
                unacknowledged messages the broker pushes to this
                connection. Without a cap the broker delivers as fast as
                the consumer acks: one slow handler accumulates messages
                in process memory, one replica can take the whole batch
                and leave its siblings idle, and an unacked backlog is
                held in RAM until the worker is OOM-killed and the whole
                lot is redelivered. Per-consumer overrides go on
                :meth:`on`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.rabbit.RabbitBroker``.

        Returns:
            MessageBroker: A facade around a ``RabbitBroker``.
        """
        _with_prefetch(options, prefetch, "default_channel")
        rabbit = _require("faststream.rabbit", "queue")
        return cls(
            rabbit.RabbitBroker(url, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def redis(
        cls,
        url: str,
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a Redis-backed broker (``[queue-redis]`` extra).

        Args:
            url (str): Redis URL, e.g. ``"redis://localhost:6379/0"``.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.redis.RedisBroker``.

        Returns:
            MessageBroker: A facade around a ``RedisBroker``.
        """
        redis = _require("faststream.redis", "queue-redis")
        return cls(
            redis.RedisBroker(url, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def kafka(
        cls,
        *bootstrap_servers: str,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a Kafka-backed broker (``[queue-kafka]`` extra).

        Kafka has no queues: a channel is a **topic**, and who gets a copy
        is decided by the consumer **group**. Consumers sharing a
        ``group_id`` (see :meth:`on`) split the topic's partitions between
        them; each distinct group reads every record. Without a group
        there is nowhere to commit an offset. A publish ``key`` (see
        :meth:`publish`) picks the partition, so the records of one key
        are read in the order they were written.

        Args:
            *bootstrap_servers (str): One or more ``host:port`` seeds.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.kafka.KafkaBroker``.

        Returns:
            MessageBroker: A facade around a ``KafkaBroker``.

        Raises:
            ValueError: When no seed is given. FastStream accepts the empty
                list and the broker fails only on ``connect()``, with
                ``KafkaConnectionError: Unable to bootstrap from []``; the
                usual cause is ``MessageBroker.kafka(**settings.kafka_kwargs())``,
                which carries every setting but the positional seeds.
        """
        if not bootstrap_servers:
            raise ValueError(
                "MessageBroker.kafka() needs at least one bootstrap server. "
                "From a KafkaSettings, use "
                "MessageBroker.kafka_from_settings(settings), or pass "
                "*settings.KAFKA_BOOTSTRAP_SERVERS before **settings.kafka_kwargs().",
            )
        kafka = _require("faststream.kafka", "queue-kafka")
        servers: str | list[str] = (
            list(bootstrap_servers)
            if len(bootstrap_servers) != 1
            else bootstrap_servers[0]
        )
        return cls(
            kafka.KafkaBroker(servers, **options),
            declare_topology=declare_topology,
        )

    @classmethod
    def kafka_from_settings(
        cls,
        settings: KafkaSettings,
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build the Kafka broker a :class:`KafkaSettings` describes.

        The seeds are positional on :meth:`kafka` and the rest comes from
        :meth:`~tempest_fastapi_sdk.settings.KafkaSettings.kafka_kwargs`,
        so a plain ``MessageBroker.kafka(**settings.kafka_kwargs())``
        would connect to FastStream's ``localhost`` default; this is the
        one call that passes both halves.

        Args:
            settings (KafkaSettings): The mixin, or a service ``Settings``
                composing it.
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.kafka.KafkaBroker``. A key that
                :meth:`~tempest_fastapi_sdk.settings.KafkaSettings.kafka_kwargs`
                also returns (``security``, ``client_id``) wins over the
                settings.

        Returns:
            MessageBroker: A facade around a ``KafkaBroker``.
        """
        return cls.kafka(
            *settings.KAFKA_BOOTSTRAP_SERVERS,
            declare_topology=declare_topology,
            **{**settings.kafka_kwargs(), **options},
        )

    @classmethod
    def nats(
        cls,
        servers: str | list[str],
        *,
        declare_topology: bool = True,
        **options: Any,
    ) -> MessageBroker:
        """Build a NATS-backed broker (``[queue-nats]`` extra).

        Args:
            servers (str | list[str]): NATS server URL(s).
            declare_topology (bool): See :meth:`__init__`.
            **options (Any): Extra keyword arguments forwarded to
                ``faststream.nats.NatsBroker``.

        Returns:
            MessageBroker: A facade around a ``NatsBroker``.
        """
        nats = _require("faststream.nats", "queue-nats")
        return cls(
            nats.NatsBroker(servers, **options),
            declare_topology=declare_topology,
        )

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
                ``correlation_id=``).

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
            options["headers"] = inject_context(dict(options.get("headers") or {}))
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

    async def _declare_exchange_once(self, exchange: ExchangeSpec) -> None:
        """Declare ``exchange`` the first time this connection publishes to it.

        Args:
            exchange (ExchangeSpec): The exchange to declare.
        """
        if exchange.name in self._declared_exchanges:
            return
        await self.broker.declare_exchange(to_rabbit_exchange(exchange))
        self._declared_exchanges.add(exchange.name)

    async def declare_retry_topology(self, topology: RetryTopology) -> None:
        """Declare and **bind** the three queues of a retry chain.

        Declaring the queues is not enough. Each one has to be bound to
        its exchange, and a chain declared without the bindings routes a
        rejected message into an exchange with nothing behind it — where
        RabbitMQ drops it silently. Verified against a real broker: with
        the bindings the message comes back on schedule, without them it
        is delivered once and disappears.

        Idempotent, like every AMQP declaration: re-declaring an exchange
        or queue with the same properties is a no-op, and re-binding an
        existing binding does nothing.

        Call it after :meth:`connect`, since it needs a live channel.

        It also tells :meth:`dead_letter` about the chain: once the budget
        is spent, a message consumed from ``topology.main`` is published
        to ``topology.dead_exchange`` and acknowledged, instead of being
        rejected back into the retry queue. A worker does not need to
        call it: subscribing with ``on(topology)`` registers the chain
        and has :meth:`connect` declare it.

        Args:
            topology (RetryTopology): The
                :class:`~tempest_fastapi_sdk.queue.RetryTopology` built
                by :func:`~tempest_fastapi_sdk.queue.retry_queues`.

        Raises:
            NotImplementedError: On a transport without exchanges. The
                chain is AMQP-specific, and pretending otherwise would
                declare nothing and report success.
        """
        self._require_exchanges()
        await self._declare_chain(topology)
        self._retry_chains[topology.main.name] = topology

    def _require_exchanges(self) -> None:
        """Refuse a retry chain on a transport that cannot express it.

        Raises:
            NotImplementedError: On a transport without exchanges. The
                chain is AMQP-specific, and pretending otherwise would
                declare nothing and report success.
        """
        if self.transport is not TransportEnum.RABBITMQ:
            raise NotImplementedError(
                "A retry topology needs AMQP exchanges; the "
                f"{self.transport.value} transport has none.",
            )

    async def _declare_chain(self, topology: RetryTopology) -> None:
        """Declare the three exchanges and queues of a chain, and bind them.

        Args:
            topology (RetryTopology): The chain to declare.
        """
        rabbit = _require("faststream.rabbit", "queue")
        pairs = (
            (topology.main, topology.main_exchange),
            (topology.retry, topology.retry_exchange),
            (topology.dead, topology.dead_exchange),
        )
        for spec, exchange_name in pairs:
            exchange = rabbit.RabbitExchange(
                exchange_name,
                type=rabbit.ExchangeType.TOPIC,
                durable=True,
            )
            await self.broker.declare_exchange(exchange)
            declared = await self.broker.declare_queue(
                resolve_channel(spec, TransportEnum.RABBITMQ),
            )
            await declared.bind(exchange_name, routing_key=topology.channel)
            logger.info(
                "Bound %s to %s (routing key %s)",
                spec.name,
                exchange_name,
                topology.channel,
            )

    def _is_last_delivery(self, queue: str) -> bool:
        """Tell whether a message rejected from ``queue`` is gone for good.

        The middleware of :meth:`dead_letter` counts the budget from
        ``x-death``, which only grows when the message comes back to the
        same queue. Only a delayed-retry chain sends it back; on any other
        queue the first reject is the last delivery, and waiting for the
        budget would mean never reporting it (#1029).

        A queue whose dead-letter exchange is not known to be a plain
        dead-letter queue may be the main queue of a chain this process
        never registered — subscribed as ``topology.main`` instead of the
        topology. Its budget is still counted, as before, and a warning
        is logged once, because the message that spends it is rejected
        back into the chain and retried for as long as the broker runs.

        Args:
            queue (str): The queue a failed message was consumed from.

        Returns:
            bool: ``True`` when the queue declares no dead-letter
            exchange, or one that feeds the dead-letter queue its spec
            names; ``False`` for a registered chain and for a dead-letter
            exchange this broker cannot see behind.
        """
        if queue in self._retry_chains:
            return False
        spec = self._specs.get(queue)
        if spec is not None:
            if spec.dead_letter is None or spec.dead_letter.queue is not None:
                return True
            exchange: str | None = spec.dead_letter.exchange
        else:
            exchange = self._subscribed_dead_letter_exchange(queue)
            if exchange is None:
                return True
        if queue not in self._unchained_warned:
            self._unchained_warned.add(queue)
            logger.warning(
                "dead_letter(): queue %s dead-letters to exchange %s, and no "
                "retry chain is registered for it, so the delivery that "
                "spends max_attempts is rejected back into that exchange. "
                "If it is the main queue of retry_queues(), subscribe with "
                "on(topology) or call declare_retry_topology(topology) in "
                "this process, or the message is retried forever. If it "
                "feeds a plain dead-letter queue, name that queue in "
                "DeadLetterSpec(queue=...) so the first failure is reported.",
                queue,
                exchange,
            )
        return False

    def _subscribed_dead_letter_exchange(self, queue: str) -> str | None:
        """Return the dead-letter exchange a subscriber declared ``queue`` with.

        For a queue subscribed without a
        :class:`~tempest_fastapi_sdk.queue.QueueSpec` (a bare name, or a
        ``RabbitQueue`` through the broker escape hatch), read from the
        arguments FastStream declares it with.

        Args:
            queue (str): The queue name.

        Returns:
            str | None: The ``x-dead-letter-exchange`` argument, or
            ``None`` when no subscriber of ``queue`` declares one.
        """
        for subscriber in self.broker.subscribers:
            declared = getattr(subscriber, "queue", None)
            if getattr(declared, "name", None) != queue:
                continue
            arguments = getattr(declared, "arguments", None) or {}
            exchange = arguments.get("x-dead-letter-exchange")
            if isinstance(exchange, str) and exchange:
                return exchange
        return None

    async def _route_to_dead(self, queue: str, message: StreamMessage[Any]) -> bool:
        """Publish an exhausted message to its retry chain's dead exchange.

        The route :meth:`dead_letter` hands the middleware. What travels
        is what :meth:`replay_dead_letters` carries back, plus the
        headers **with** the broker's ``x-death`` record, which is the
        message's failure history and what the replay strips: the body
        as bytes, ``message_id``, ``correlation_id``, ``content_type``,
        ``content_encoding``, ``priority``, ``timestamp``, ``type`` and
        ``reply_to``, persisted, under the chain's routing key.

        Args:
            queue (str): The queue the message was consumed from.
            message (StreamMessage[Any]): The message whose budget is spent.

        Returns:
            bool: ``True`` when the message was published to a dead
            exchange; ``False`` when ``queue`` is not the main queue of a
            chain declared through :meth:`declare_retry_topology`.
        """
        topology = self._retry_chains.get(queue)
        if topology is None:
            return False
        raw = message.raw_message
        await self.broker.publish(
            raw.body,
            exchange=topology.dead_exchange,
            routing_key=topology.channel,
            persist=True,
            message_id=raw.message_id,
            correlation_id=raw.correlation_id,
            content_type=raw.content_type,
            content_encoding=raw.content_encoding,
            headers=dict(raw.headers or {}),
            priority=raw.priority,
            timestamp=raw.timestamp,
            message_type=raw.type,
            reply_to=raw.reply_to,
        )
        logger.warning(
            "Dead-lettered %s from %s to %s after %d attempt(s)",
            raw.message_id or "<no id>",
            queue,
            topology.dead_exchange,
            delivery_attempt(message),
        )
        return True

    def dead_letter(
        self,
        sink: DeadLetterSink,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        """Route terminally-failed consumes to ``sink``.

        Without this, a handler that raises loses its message: the ack
        policy rejects it and, unless the queue declares a dead-letter
        exchange, the broker discards it with no error surface at all.

        On the main queue of a chain registered through :meth:`on` or
        :meth:`declare_retry_topology`, the delivery that spends
        ``max_attempts`` is published to the chain's ``dead_exchange``
        under its channel, the original is acknowledged, and the sink is
        called once.

        On a queue the broker will not deliver again — no dead-letter
        exchange, or one feeding the dead-letter queue its
        :class:`~tempest_fastapi_sdk.queue.DeadLetterSpec` names, as
        :meth:`QueueSpec.consumer
        <tempest_fastapi_sdk.queue.QueueSpec.consumer>` builds — the
        **first** failure is terminal: the sink is called once and the
        message is rejected, so the queue's own dead-letter setting
        decides where it goes. ``max_attempts`` does not apply there,
        since nothing would ever count past one.

        On a queue with a dead-letter exchange the broker cannot see
        behind, the budget is counted from ``x-death`` as on a chain, a
        warning is logged once for that queue, and the sink is called on
        every delivery at or past the budget.

        The sink is the **same**
        :class:`~tempest_fastapi_sdk.tasks.DeadLetterSink` protocol the
        task path uses, so `DbDeadLetterSink` and the admin panel work
        unchanged and a dead task and a dead event share one screen.

        Call it **before** :meth:`connect`.

        Args:
            sink (DeadLetterSink): Where dead events go.
            max_attempts (int): Deliveries to allow before reporting.
                Must match the
                :class:`~tempest_fastapi_sdk.queue.ConsumerRetryPolicy`
                used to build the retry topology, if any.
        """
        self.broker.add_middleware(
            make_dead_letter_middleware(
                sink,
                max_attempts=max_attempts,
                route=self._route_to_dead,
                terminal=self._is_last_delivery,
            ),
        )

    def deduplicate(
        self,
        store: DedupStore,
        *,
        ttl_seconds: int = DEFAULT_DEDUP_TTL_SECONDS,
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
        """
        self.broker.add_middleware(
            make_dedup_middleware(store, ttl_seconds=ttl_seconds),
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

    async def declare_topology(self) -> list[str]:
        """Declare the dead-letter exchanges and queues the specs name.

        A queue carrying ``x-dead-letter-exchange`` is declared happily
        by RabbitMQ even when that exchange does not exist — and then
        every rejected message is dropped at routing time, silently. The
        same happens when the exchange exists and **no queue is bound**
        to it: routing finds no destination and the message is gone. So
        the exchange is declared, and a spec whose
        :class:`~tempest_fastapi_sdk.queue.DeadLetterSpec` names a
        ``queue`` gets that queue declared and bound under its routing
        key. :meth:`connect` calls this before the subscribers start,
        unless the broker was built with ``declare_topology=False``.

        A :class:`~tempest_fastapi_sdk.queue.RetryTopology` subscribed
        through :meth:`on` is declared and bound here as well, as
        :meth:`declare_retry_topology` would, so the worker that consumes
        the chain needs no step of its own.

        Idempotent: declaring an exchange that already exists with the
        same properties is a no-op in AMQP. Only durable topic exchanges
        are declared, which is what a dead-letter exchange should be —
        a non-durable one would vanish on restart and take the routing
        with it.

        Returns:
            list[str]: The exchange names declared, in sorted order.
            Empty on a transport with no such concept, or when no spec
            asked for dead-lettering and no chain is registered.
        """
        if self.transport is not TransportEnum.RABBITMQ:
            return []
        exchanges = sorted(
            {
                spec.dead_letter.exchange
                for spec in self._specs.values()
                if spec.dead_letter is not None
            }
            | {
                name
                for topology in self._retry_chains.values()
                for name in (
                    topology.main_exchange,
                    topology.retry_exchange,
                    topology.dead_exchange,
                )
            },
        )
        if not exchanges:
            return []
        rabbit = _require("faststream.rabbit", "queue")
        for name in exchanges:
            await self.broker.declare_exchange(
                rabbit.RabbitExchange(
                    name,
                    type=rabbit.ExchangeType.TOPIC,
                    durable=True,
                ),
            )
            logger.info("Declared dead-letter exchange %s", name)
        for spec in self._specs.values():
            dead_letter = spec.dead_letter
            if dead_letter is None or dead_letter.queue is None:
                continue
            declared = await self.broker.declare_queue(
                rabbit.RabbitQueue(
                    dead_letter.queue,
                    durable=True,
                    arguments={QUEUE_TYPE_ARG: spec.queue_type.value},
                ),
            )
            await declared.bind(
                dead_letter.exchange,
                routing_key=dead_letter.routing_key,
            )
            logger.info(
                "Bound dead-letter queue %s to %s (routing key %s)",
                dead_letter.queue,
                dead_letter.exchange,
                dead_letter.routing_key,
            )
        for topology in self._retry_chains.values():
            await self._declare_chain(topology)
        return exchanges

    async def replay_dead_letters(
        self,
        source: QueueSpec | RetryTopology | str,
        *,
        into: str | None = None,
        limit: int = DEFAULT_REPLAY_LIMIT,
    ) -> int:
        """Move dead-lettered messages back to the queue they failed on.

        For after the fix: each message is read from the dead-letter
        queue, republished **straight to the origin queue** through the
        default exchange — never to the shared exchange, which would hand
        a second copy to every other consumer of the event — and only
        then acknowledged. A publish that fails puts the message back on
        the dead-letter queue and stops the run, so a message is never
        acknowledged without having been delivered somewhere. The origin
        queue is checked first: through the default exchange, a publish to
        a queue that does not exist raises nothing — the broker hands the
        message back as unroutable — and acking after it would lose it.

        What travels: the body as bytes, ``message_id`` (the
        deduplication key, so a consumer with
        :meth:`deduplicate` still recognises it), ``content_type``,
        ``content_encoding``, ``correlation_id``, ``priority``,
        ``timestamp``, ``type``, ``reply_to`` and the headers, persisted.
        ``expiration``, ``app_id`` and ``user_id`` do not: a replay is a
        new delivery, not a resurrection of the old one's lifetime;
        FastStream's publish takes no ``app_id``; and the broker checks
        ``user_id`` against the replaying connection's login, so the
        original's would be refused. The broker's ``x-death``
        bookkeeping is dropped: the retry middleware counts attempts from
        it, and a replayed message that kept it would be given up on at
        its first failure instead of getting a fresh budget.

        At least once, not exactly once: when the publish succeeds and the
        ``ack`` that follows fails (the connection drops between them),
        the message is both back on the origin queue and still on the
        dead-letter queue, and the next replay delivers it again. A
        consumer with :meth:`deduplicate` skips the second copy by its
        ``message_id``.

        Args:
            source (QueueSpec | RetryTopology | str): Where the dead
                messages are. A spec built with a dead-letter ``queue``
                (as :meth:`QueueSpec.consumer
                <tempest_fastapi_sdk.queue.QueueSpec.consumer>` builds
                it) replays that queue into the spec's own; a
                :class:`~tempest_fastapi_sdk.queue.RetryTopology` replays
                its ``.dead`` queue into its main one; a bare name is the
                dead-letter queue itself and needs ``into``.
            into (str | None): The queue to return messages to. Only for
                a bare name; the other forms already say.
            limit (int): Most messages to move in this call. A message
                that fails again lands back on the dead-letter queue
                behind the others, so without a cap a still-broken
                consumer turns the replay into a loop.

        Returns:
            int: How many messages went back.

        Raises:
            ValueError: When ``limit`` is not positive, when a bare name
                comes without ``into`` (or a spec/topology with it), or
                when the spec names no dead-letter queue.
            NotImplementedError: On a transport without queues to read
                from.
            RuntimeError: When :meth:`connect` has not been called yet.
            aiormq.exceptions.ChannelNotFoundEntity: When the dead-letter
                queue or the origin queue does not exist. Nothing is read.
        """
        if limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit!r}.")
        dead, origin = _replay_route(source, into)
        if self.transport is not TransportEnum.RABBITMQ:
            raise NotImplementedError(
                "Replaying dead letters needs AMQP queues; the "
                f"{self.transport.value} transport has none.",
            )
        if not self._started:
            raise RuntimeError(
                "MessageBroker.connect() must be called before replaying.",
            )
        rabbit = _require("faststream.rabbit", "queue")
        await self.broker.declare_queue(rabbit.RabbitQueue(origin, declare=False))
        queue = await self.broker.declare_queue(
            rabbit.RabbitQueue(dead, declare=False),
        )
        moved = 0
        while moved < limit:
            raw = await queue.get(no_ack=False, fail=False)
            if raw is None:
                break
            try:
                await self.broker.publish(
                    raw.body,
                    routing_key=origin,
                    persist=True,
                    message_id=raw.message_id,
                    correlation_id=raw.correlation_id,
                    content_type=raw.content_type,
                    content_encoding=raw.content_encoding,
                    headers=replay_headers(raw.headers),
                    priority=raw.priority,
                    timestamp=raw.timestamp,
                    message_type=raw.type,
                    reply_to=raw.reply_to,
                )
            except BaseException:
                await _requeue(raw)
                raise
            await raw.ack()
            moved += 1
        logger.info("Replayed %d message(s) from %s into %s", moved, dead, origin)
        return moved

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
