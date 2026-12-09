"""Topology, retry and dead-letter half of ``MessageBroker``.

Internal mixin: exchange and retry-chain declaration, dead-letter
routing, :meth:`declare_topology` and :meth:`replay_dead_letters`.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.queue._broker_support import (
    _replay_route,
    _requeue,
    _require,
)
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
    QueueSpec,
    TransportEnum,
    resolve_channel,
    to_rabbit_exchange,
)

if TYPE_CHECKING:
    from faststream.broker.core.usecase import BrokerUsecase
    from faststream.message import StreamMessage

    from tempest_fastapi_sdk.tasks.observability import DeadLetterSink


logger = logging.getLogger("tempest_fastapi_sdk.queue")


class _BrokerReliabilityMixin:
    """Topology, retry and dead-letter methods mixed into :class:`MessageBroker`.

    Reads the state :class:`MessageBroker` sets in ``__init__``; the
    annotations below exist for the type checker only.
    """

    if TYPE_CHECKING:
        broker: BrokerUsecase[Any, Any]
        _started: bool
        _specs: dict[str, QueueSpec]
        _declared_exchanges: set[str]
        _retry_chains: dict[str, RetryTopology]
        _unchained_warned: set[str]

        @property
        def transport(self) -> TransportEnum:
            """Return the transport the facade wraps."""
            ...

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
