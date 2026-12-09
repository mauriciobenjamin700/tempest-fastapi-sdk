"""Module-level helpers behind :class:`~tempest_fastapi_sdk.queue.MessageBroker`.

Optional-import resolution, publish keyword probing, prefetch and ack
policy translation, Kafka consumer options and dead-letter replay
routing. Internal: the public names stay importable from
:mod:`tempest_fastapi_sdk.queue.broker`.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.queue.reliability import RetryTopology
from tempest_fastapi_sdk.queue.topology import (
    OffsetResetEnum,
    QueueSpec,
    TransportEnum,
    UnsupportedTopologyError,
    channel_name,
)

if TYPE_CHECKING:
    from faststream import AckPolicy


logger = logging.getLogger("tempest_fastapi_sdk.queue")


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
