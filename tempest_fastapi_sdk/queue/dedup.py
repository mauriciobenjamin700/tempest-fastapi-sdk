"""Consume-side deduplication for an at-least-once transport.

RabbitMQ redelivers. Not rarely — on worker restart, on a nack with
requeue, on an ack lost to a network blip. The facade has always said so:

> "Delivery is at-least-once, so handlers should be idempotent."

and then offered nothing to make one. Every service ended up writing the
same "have I seen this id?" check, or not writing it and charging the
customer twice.

This module is that check, in two phases, so a worker dying mid-handler
does not turn "processed twice" into "processed never":

1. **claim** — the first delivery marks the key ``in_flight`` and runs.
2. **complete** — success marks it ``done``; the next delivery of the
   same id is skipped.
3. **release** — a failure clears the key, so a retry actually retries.

!!! danger "This is not exactly-once, and nothing here is"
    The mark and the handler's side effect are not atomic. A crash
    between them leaves an ``in_flight`` key that expires, after which
    the message runs again — at-least-once, with a much smaller window.
    Exactly-once across a broker and a database needs the effect and the
    mark in **one transaction**, which is what
    :class:`~tempest_fastapi_sdk.db.BaseOutboxModel` does on the producer
    side and what an ``INSERT ... ON CONFLICT DO NOTHING`` on a natural
    key does on the consumer side.

**Prefer the database when you can.** If the handler's effect is already
keyed by something the domain owns — an order id, a payment reference —
then a unique constraint plus ``ON CONFLICT DO NOTHING`` is idempotent
with no extra moving part, no TTL to tune and no second store to run.
Reach for this module when the effect is *not* a row: sending an email,
calling a third party, publishing downstream.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Protocol, runtime_checkable

from tempest_fastapi_sdk.core.enums import BaseStrEnum

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from faststream import BaseMiddleware
    from faststream.message import StreamMessage
    from faststream.types import AsyncFuncAny

DEFAULT_DEDUP_TTL_SECONDS: Final[int] = 86_400
"""How long a processed message id is remembered.

Twenty-four hours comfortably outlives every redelivery cause that is not
an outage — a restart, a requeue, a lost ack — while keeping the key
space bounded. Raise it if your retry topology can hold a message longer
than that, because a key that expires before the last retry lets the
message run twice.
"""

MESSAGE_ID_HEADER: Final[str] = "message_id"
"""Header carrying the publish-side id on a transport without the field.

AMQP has a ``message_id`` property; Kafka, NATS and Redis do not, and
FastStream's ``publish`` on them takes no ``message_id`` keyword.
:meth:`~tempest_fastapi_sdk.queue.MessageBroker.publish` puts the id in
this header there instead, so a message published twice under one id is
recognized as the same message wherever it lands. Named like the
``correlation_id`` header FastStream itself writes on those transports.
"""

IN_FLIGHT: Final[str] = "in_flight"
"""Marker value for a message some worker is processing right now."""

DONE: Final[str] = "done"
"""Marker value for a message that completed successfully."""


class DedupStateEnum(BaseStrEnum):
    """What the store knew about a message id when it was claimed.

    Attributes:
        NEW: Never seen. The handler runs.
        IN_FLIGHT: Another delivery of the same id is being processed. The
            handler does **not** run and the message is rejected, so the
            retry topology offers it again later — by which time the
            other worker has either finished (``DONE``, skip) or died
            (key expired, re-run).
        DONE: Already processed successfully. The handler does not run and
            the message is acknowledged.
    """

    NEW = "new"
    IN_FLIGHT = "in_flight"
    DONE = "done"


class ConcurrentDeliveryError(RuntimeError):
    """The same message id is already being processed elsewhere.

    Raised so the broker rejects the duplicate rather than acknowledging
    it. Acknowledging would be the dangerous choice: the in-flight worker
    may still fail, and the copy that could have retried would be gone.
    """


@runtime_checkable
class DedupStore(Protocol):
    """Where processed message ids are remembered.

    Three operations, because two-phase marking needs them. :meth:`claim`
    must be **atomic** — two workers claiming the same id concurrently
    must not both receive :attr:`DedupStateEnum.NEW`, which is why it is one
    call rather than a get followed by a set.
    """

    async def claim(self, key: str, *, ttl_seconds: int) -> DedupStateEnum:
        """Mark ``key`` in-flight if it is unseen, and report what it was.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long the mark lives.

        Returns:
            DedupStateEnum: What the store held before this call.
        """
        ...

    async def complete(self, key: str, *, ttl_seconds: int) -> None:
        """Mark ``key`` as successfully processed.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long to remember it.
        """
        ...

    async def release(self, key: str) -> None:
        """Forget ``key`` so a later delivery processes it again.

        Args:
            key (str): The message id.
        """
        ...


_SWEEP_EVERY: int = 1000
"""Store operations between two sweeps of expired marks.

The value :class:`~tempest_fastapi_sdk.api.middlewares.quota.MemoryQuotaStore`
already uses: a sweep walks every mark, so running it once per thousand
operations keeps its cost per operation a thousandth of the table size.
"""


@dataclass
class MemoryDedupStore:
    """In-process :class:`DedupStore`, for one replica and for tests.

    Correct only while a single process consumes the channel — two
    replicas each keep their own table and neither sees the other's
    claims, so a redelivery routed to the sibling runs the handler again.
    Use :class:`RedisDedupStore` for anything with more than one worker.

    Message ids are unique by design, so almost no key is read twice: an
    expired mark is dropped when its key is read, and every 1000 claims,
    completions or releases a sweep drops every other expired mark, which
    keeps the table at the marks still inside their TTL.

    Attributes:
        entries (MutableMapping[str, tuple[str, float]]): Key to
            ``(marker, expires_at)``.
        max_entries (int | None): The most marks kept at once. ``None``
            (default) bounds the table only by expiry. When set, writing a
            new key into a full table drops the expired marks and then, if
            still full, the mark written longest ago — a redelivery of that
            message is then treated as new and runs the handler again, so
            size it above the messages expected inside one TTL.

    Raises:
        ValueError: When ``max_entries`` is not positive.
    """

    entries: MutableMapping[str, tuple[str, float]] = field(default_factory=dict)
    max_entries: int | None = field(default=None, kw_only=True)
    _ops: int = field(default=0, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        """Validate ``max_entries``.

        Raises:
            ValueError: When ``max_entries`` is not positive.
        """
        if self.max_entries is not None and self.max_entries < 1:
            raise ValueError("max_entries must be positive")

    def _tick(self, now: float) -> None:
        """Count one operation and sweep when the count comes round.

        Args:
            now (float): The current monotonic time.
        """
        self._ops += 1
        if self._ops >= _SWEEP_EVERY:
            self._ops = 0
            self._sweep(now)

    def _sweep(self, now: float) -> None:
        """Drop every mark whose expiry is not after ``now``.

        Args:
            now (float): The current monotonic time.
        """
        expired = [
            key for key, (_, expires_at) in self.entries.items() if expires_at <= now
        ]
        for key in expired:
            del self.entries[key]

    def _write(self, key: str, marker: str, expires_at: float, now: float) -> None:
        """Store ``marker`` under ``key``, evicting when the table is full.

        Args:
            key (str): The message id.
            marker (str): ``IN_FLIGHT`` or ``DONE``.
            expires_at (float): Monotonic time the mark stops being live.
            now (float): The current monotonic time.
        """
        self.entries.pop(key, None)
        if self.max_entries is not None and len(self.entries) >= self.max_entries:
            self._sweep(now)
            while len(self.entries) >= self.max_entries:
                del self.entries[next(iter(self.entries))]
        self.entries[key] = (marker, expires_at)

    def _live(self, key: str, now: float) -> str | None:
        """Return the marker for ``key`` when it has not expired.

        Args:
            key (str): The message id.
            now (float): The current monotonic time.

        Returns:
            str | None: The marker, or ``None`` when absent or expired.
        """
        entry = self.entries.get(key)
        if entry is None:
            return None
        marker, expires_at = entry
        if expires_at <= now:
            self.entries.pop(key, None)
            return None
        return marker

    async def claim(self, key: str, *, ttl_seconds: int) -> DedupStateEnum:
        """Claim ``key``, reporting what the store already held.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long the mark lives.

        Returns:
            DedupStateEnum: The prior state.
        """
        now = time.monotonic()
        self._tick(now)
        marker = self._live(key, now)
        if marker == DONE:
            return DedupStateEnum.DONE
        if marker == IN_FLIGHT:
            return DedupStateEnum.IN_FLIGHT
        self._write(key, IN_FLIGHT, now + ttl_seconds, now)
        return DedupStateEnum.NEW

    async def complete(self, key: str, *, ttl_seconds: int) -> None:
        """Mark ``key`` done.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long to remember it.
        """
        now = time.monotonic()
        self._tick(now)
        self._write(key, DONE, now + ttl_seconds, now)

    async def release(self, key: str) -> None:
        """Drop ``key``.

        Args:
            key (str): The message id.
        """
        self._tick(time.monotonic())
        self.entries.pop(key, None)


class RedisDedupStore:
    """:class:`DedupStore` backed by an async ``redis`` client.

    :meth:`claim` is a single ``SET key in_flight NX EX ttl``, so the
    atomicity two-phase marking depends on comes from Redis rather than
    from a lock of our own — two workers racing on the same id cannot
    both be told ``NEW``.
    """

    def __init__(self, client: Any, *, prefix: str = "tempest:dedup:") -> None:
        """Wrap a Redis client.

        Args:
            client (Any): An async ``redis.asyncio.Redis``-compatible
                client exposing ``set``, ``get`` and ``delete``.
            prefix (str): Key namespace, so dedup keys never collide with
                the application's own.
        """
        self.client: Any = client
        self.prefix: str = prefix

    def _key(self, key: str) -> str:
        """Namespace a message id.

        Args:
            key (str): The message id.

        Returns:
            str: The Redis key.
        """
        return f"{self.prefix}{key}"

    async def claim(self, key: str, *, ttl_seconds: int) -> DedupStateEnum:
        """Claim ``key`` atomically via ``SET NX``.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long the mark lives.

        Returns:
            DedupStateEnum: The prior state. A lost race reads the current
            value to tell ``IN_FLIGHT`` from ``DONE``; a key that expires
            between the two calls reads as ``DONE``, which skips one
            message rather than running it twice — the safer way to be
            wrong for a handler that is not free to repeat.
        """
        stored = await self.client.set(
            self._key(key),
            IN_FLIGHT,
            nx=True,
            ex=ttl_seconds,
        )
        if stored:
            return DedupStateEnum.NEW
        current = await self.client.get(self._key(key))
        marker = current.decode() if isinstance(current, bytes) else current
        return DedupStateEnum.IN_FLIGHT if marker == IN_FLIGHT else DedupStateEnum.DONE

    async def complete(self, key: str, *, ttl_seconds: int) -> None:
        """Mark ``key`` done.

        Args:
            key (str): The message id.
            ttl_seconds (int): How long to remember it.
        """
        await self.client.set(self._key(key), DONE, ex=ttl_seconds)

    async def release(self, key: str) -> None:
        """Drop ``key``.

        Args:
            key (str): The message id.
        """
        await self.client.delete(self._key(key))


def _kafka_record_key(message: Any) -> str | None:
    """Return ``topic:partition:offset`` when ``message`` wraps a Kafka record.

    FastStream gives a Kafka message the id ``<offset>-<timestamp>``. The
    offset is per partition, so two records at the same offset of two
    partitions, written in the same millisecond, share that id — and the
    second would be skipped as already processed. The record's coordinates
    name it uniquely within the cluster, and a redelivery of the same
    record carries the same ones.

    Args:
        message (Any): The FastStream message.

    Returns:
        str | None: The coordinates, or ``None`` when the raw message is
        not a single Kafka record.
    """
    raw = getattr(message, "raw_message", None)
    topic = getattr(raw, "topic", None)
    partition = getattr(raw, "partition", None)
    offset = getattr(raw, "offset", None)
    if not (
        isinstance(topic, str)
        and isinstance(partition, int)
        and isinstance(offset, int)
    ):
        return None
    return f"{topic}:{partition}:{offset}"


def message_key(message: object) -> str | None:
    """Return the id a message is deduplicated by.

    In order: the :data:`MESSAGE_ID_HEADER` header, which
    :meth:`~tempest_fastapi_sdk.queue.MessageBroker.publish` writes on a
    transport without a ``message_id`` field (Kafka, NATS, Redis); the
    coordinates of a Kafka record published by something else; the
    broker's ``message_id``, which the facade sets on every AMQP publish;
    and ``correlation_id`` for anything else.

    Args:
        message (object): The FastStream message.

    Returns:
        str | None: The key, or ``None`` when the message carries neither
        — in which case dedup is skipped rather than guessed at, because
        a key derived from the body would silently collapse two
        legitimately identical events into one.
    """
    headers = getattr(message, "headers", None)
    if isinstance(headers, Mapping):
        header = headers.get(MESSAGE_ID_HEADER)
        if header:
            return str(header)
    record = _kafka_record_key(message)
    if record is not None:
        return record
    for attribute in ("message_id", "correlation_id"):
        value = getattr(message, attribute, None)
        if value:
            return str(value)
    return None


_SCOPE_IGNORED_LOG_KEYS: Final[frozenset[str]] = frozenset({"message_id"})
"""Log-context keys that describe the message, not the subscriber."""


def consumer_scope(subscriber: object) -> str | None:
    """Return the identity of the subscriber a message is consumed by.

    One publish reaches several subscribers on a fan-out topology: each
    queue bound to an exchange, each Kafka consumer group on a topic, each
    NATS queue group on a subject, each consumer group on a Redis stream.
    Every copy carries the same message id, so a dedup key without the
    subscriber in it lets the first one to finish skip all the others.

    The scope is built from FastStream's own per-transport description of
    the subscriber (``get_log_context(None)``: queue and exchange on
    RabbitMQ, topic and ``group_id`` on Kafka, subject and queue group on
    NATS, channel on Redis) plus the consumer group of a Redis stream,
    which that description leaves out. Every value is a name the
    application declares, so the scope is stable across restarts and
    replicas: competing consumers of one queue or group share it, which is
    what makes a redelivery to another replica recognized.

    Args:
        subscriber (object): The FastStream subscriber, as FastStream puts
            it in the consume context under ``handler_``.

    Returns:
        str | None: The scope, or ``None`` when ``subscriber`` exposes no
        description (a test double, an unknown transport).
    """
    get_log_context = getattr(subscriber, "get_log_context", None)
    if not callable(get_log_context):
        return None
    described = get_log_context(None)
    if not isinstance(described, Mapping):
        return None
    parts: list[str] = [
        f"{name}={value}"
        for name, value in sorted(described.items())
        if name not in _SCOPE_IGNORED_LOG_KEYS and value
    ]
    stream_group = getattr(getattr(subscriber, "stream_sub", None), "group", None)
    if stream_group:
        parts.append(f"stream_group={stream_group}")
    if not parts:
        return None
    return ",".join(parts)


def make_dedup_middleware(
    store: DedupStore,
    *,
    ttl_seconds: int = DEFAULT_DEDUP_TTL_SECONDS,
    per_consumer: bool = True,
) -> type[BaseMiddleware]:
    """Build a FastStream middleware that runs each id at most once.

    By default the key is ``<subscriber scope>|<message id>`` (see
    :func:`consumer_scope`), so each consumer queue, Kafka group or
    stream group of a fan-out runs the message once, and a redelivery to
    the same subscriber is still skipped. The bare id was the key up to
    1.6.1: on a fan-out the first subscriber to finish marked the id done
    and every sibling skipped its copy, silently.

    Args:
        store (DedupStore): Where processed ids are remembered.
        ttl_seconds (int): How long an id is remembered. Must outlive the
            retry topology's total delay, or the last retry of a message
            will run as if it were new.
        per_consumer (bool): Scope the key to the consuming subscriber.
            ``False`` keys on the bare message id again, so one id runs
            once across every subscriber sharing ``store`` — only right
            when no two subscribers are meant to see the same message.

    Returns:
        type[BaseMiddleware]: A ``faststream.BaseMiddleware`` subclass.

    Raises:
        ImportError: When the ``[queue]`` extra is not installed.
    """
    from tempest_fastapi_sdk.queue._broker_support import _require

    _require("faststream", "queue")
    from faststream import BaseMiddleware

    class _DedupMiddleware(BaseMiddleware):
        """Claim, run, then mark done — or release so a retry retries."""

        async def consume_scope(
            self,
            call_next: AsyncFuncAny,
            msg: StreamMessage[Any],
        ) -> Any:
            """Run the handler at most once per message id.

            Args:
                call_next (AsyncFuncAny): The next middleware or the handler.
                msg (StreamMessage[Any]): The message being consumed.

            Returns:
                Any: The handler's result, or ``None`` when the message
                was recognized as already processed.

            Raises:
                ConcurrentDeliveryError: When another worker holds the
                    claim, so the broker rejects this copy instead of
                    acknowledging one that may still fail.
                BaseException: Whatever the handler raised, after the
                    claim is released so a retry is not skipped.
            """
            base = message_key(msg)
            if base is None:
                return await call_next(msg)
            scope = (
                consumer_scope(self.context.get("handler_")) if per_consumer else None
            )
            key = f"{scope}|{base}" if scope else base

            state = await store.claim(key, ttl_seconds=ttl_seconds)
            if state is DedupStateEnum.DONE:
                return None
            if state is DedupStateEnum.IN_FLIGHT:
                raise ConcurrentDeliveryError(
                    f"Message {key} is already being processed; rejecting this "
                    "delivery so it is offered again rather than acknowledged "
                    "on behalf of a worker that may still fail.",
                )

            try:
                result = await call_next(msg)
            except Exception:
                await store.release(key)
                raise
            await store.complete(key, ttl_seconds=ttl_seconds)
            return result

    return _DedupMiddleware


__all__: list[str] = [
    "DEFAULT_DEDUP_TTL_SECONDS",
    "DONE",
    "IN_FLIGHT",
    "MESSAGE_ID_HEADER",
    "ConcurrentDeliveryError",
    "DedupStateEnum",
    "DedupStore",
    "MemoryDedupStore",
    "RedisDedupStore",
    "consumer_scope",
    "make_dedup_middleware",
    "message_key",
]
