"""The dead-letter middleware ends a delayed-retry chain (#1026).

With ``retry_queues`` the main queue's dead-letter exchange **is** the
retry queue, so a message whose budget is spent and is rejected goes
round again. Measured on RabbitMQ 4 before the fix: in 2.5 s a message
with ``max_attempts=2`` was delivered 13 times, the sink was called 12
times, and ``<channel>.dead`` stayed empty. These tests drive the same
chain with a stand-in broker that redelivers every reject with one more
``x-death`` round, so the loop is reproduced without a container; the
real broker is in ``tests/queue/test_fanout_live.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from faststream._internal.context.repository import ContextRepo
from faststream.exceptions import AckMessage

from tempest_fastapi_sdk.queue import MessageBroker, RetryTopology, retry_queues
from tempest_fastapi_sdk.queue.reliability import make_dead_letter_middleware
from tempest_fastapi_sdk.tasks import DeadLetter

AMQP_URL: str = "amqp://guest:guest@localhost:5672/"

LOOP_CAP: int = 20
"""Deliveries after which the stand-in broker calls the chain a loop."""


class _Raw:
    """Stand-in ``aio_pika.IncomingMessage`` carrying the AMQP properties."""

    def __init__(self, headers: dict[str, Any]) -> None:
        """Record the properties the dead route copies.

        Args:
            headers (dict[str, Any]): The message headers.
        """
        self.body: bytes = b'{"id":"1"}'
        self.headers: dict[str, Any] = headers
        self.message_id: str = "m-1"
        self.correlation_id: str = "c-1"
        self.content_type: str = "application/json"
        self.content_encoding: str | None = None
        self.priority: int = 0
        self.timestamp: None = None
        self.type: str = "order.paid"
        self.reply_to: str | None = None


class _Message:
    """Stand-in FastStream message that records how it was settled."""

    def __init__(self, rounds: int) -> None:
        """Build the delivery that follows ``rounds`` failed rounds.

        Args:
            rounds (int): Retry rounds already behind the message.
        """
        headers: dict[str, Any] = {"x-tenant": "acme"}
        if rounds:
            headers["x-death"] = [
                {"count": rounds, "queue": "orders.paid", "reason": "rejected"},
                {"count": rounds, "queue": "orders.paid.retry", "reason": "expired"},
            ]
        self.headers: dict[str, Any] = headers
        self.raw_message: _Raw = _Raw(headers)
        self.message_id: str = "m-1"
        self.body: bytes = self.raw_message.body
        self.acked: bool = False

    async def ack(self) -> None:
        """Record the ack."""
        self.acked = True


class _Subscriber:
    """Stand-in subscriber: the middleware reads ``handler_.queue.name``."""

    def __init__(self, queue: str) -> None:
        """Record the queue name.

        Args:
            queue (str): The queue the subscriber reads from.
        """

        class _Queue:
            name: str = queue

        self.queue: type[_Queue] = _Queue


class _Sink:
    """Sink that keeps every dead letter it is handed."""

    def __init__(self) -> None:
        """Start empty."""
        self.received: list[DeadLetter] = []

    async def __call__(self, dead_letter: DeadLetter) -> None:
        """Record one dead letter.

        Args:
            dead_letter (DeadLetter): The reported failure.
        """
        self.received.append(dead_letter)


class _RabbitRecorder:
    """Stand-in RabbitBroker recording declarations and publishes.

    Named with ``Rabbit`` on purpose: ``detect_transport`` classifies by
    class name.
    """

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.published: list[tuple[bytes, dict[str, Any]]] = []

    async def declare_exchange(self, exchange: Any) -> Any:
        """Accept an exchange declaration.

        Args:
            exchange (Any): The exchange.

        Returns:
            Any: The exchange.
        """
        return exchange

    async def declare_queue(self, queue: Any) -> Any:
        """Accept a queue declaration.

        Args:
            queue (Any): The queue.

        Returns:
            Any: An object whose ``bind`` does nothing.
        """

        class _Bound:
            async def bind(self, exchange: str, *, routing_key: str) -> None:
                """Accept the binding."""

        return _Bound()

    async def publish(self, message: bytes, **options: Any) -> None:
        """Record one publish.

        Args:
            message (bytes): The body.
            **options (Any): The publish options.
        """
        self.published.append((message, options))


def _topology() -> RetryTopology:
    """Build the chain the tests consume from.

    Returns:
        RetryTopology: ``orders.paid`` with ``orders.dead`` as dead exchange.
    """
    return retry_queues(
        "orders.paid",
        retry_exchange="orders.retry",
        main_exchange="orders",
        dead_exchange="orders.dead",
    )


@contextmanager
def _consuming(context: ContextRepo, queue: str) -> Iterator[None]:
    """Enter the subscriber into the context, as FastStream does.

    Args:
        context (ContextRepo): The context the middleware reads.
        queue (str): The queue being consumed.

    Yields:
        None: While the subscriber is in scope.
    """
    with context.scope("handler_", _Subscriber(queue)):
        yield


async def _deliver(
    middleware_cls: Any,
    message: _Message,
    *,
    queue: str = "orders.paid",
    error: Exception | None = None,
) -> bool:
    """Run one failing delivery and report whether it was rejected.

    Args:
        middleware_cls (Any): The middleware under test.
        message (_Message): The delivery.
        queue (str): The queue it is consumed from.
        error (Exception | None): What the handler raises; a
            ``RuntimeError`` when ``None``.

    Returns:
        bool: ``True`` when the broker would reject it (raised, not acked).
    """
    context = ContextRepo()
    failure = error or RuntimeError("boom")

    async def call_next(_: Any) -> None:
        raise failure

    with _consuming(context, queue):
        try:
            await middleware_cls(message, context=context).consume_scope(
                call_next, message
            )
        except type(failure):
            return not message.acked
    return False


class TestTheChainEnds:
    async def _run_chain(
        self, *, declare: bool, max_attempts: int = 2
    ) -> tuple[int, _Sink, _RabbitRecorder]:
        """Deliver until the message is settled or :data:`LOOP_CAP` is hit.

        Args:
            declare (bool): Whether ``declare_retry_topology`` ran.
            max_attempts (int): The dead-letter budget.

        Returns:
            tuple[int, _Sink, _RabbitRecorder]: Deliveries made, the sink
            and the recorder.
        """
        sink = _Sink()
        mq = MessageBroker.rabbitmq(AMQP_URL)
        mq.dead_letter(sink, max_attempts=max_attempts)
        middleware_cls = mq.broker.middlewares[-1]
        recorder = _RabbitRecorder()
        object.__setattr__(mq, "broker", recorder)
        if declare:
            await mq.declare_retry_topology(_topology())
        deliveries = 0
        while deliveries < LOOP_CAP:
            message = _Message(rounds=deliveries)
            deliveries += 1
            if not await _deliver(middleware_cls, message):
                break
        return deliveries, sink, recorder

    async def test_the_exhausting_delivery_leaves_the_chain(self) -> None:
        deliveries, sink, recorder = await self._run_chain(declare=True)
        assert deliveries == 2
        assert len(sink.received) == 1
        assert len(recorder.published) == 1

    async def test_the_message_goes_to_the_dead_exchange_with_its_properties(
        self,
    ) -> None:
        _, _, recorder = await self._run_chain(declare=True)
        body, options = recorder.published[0]
        assert body == b'{"id":"1"}'
        assert options["exchange"] == "orders.dead"
        assert options["routing_key"] == "orders.paid"
        assert options["persist"] is True
        assert options["message_id"] == "m-1"
        assert options["correlation_id"] == "c-1"
        assert options["content_type"] == "application/json"
        assert options["message_type"] == "order.paid"
        assert options["headers"]["x-tenant"] == "acme"
        assert options["headers"]["x-death"][0]["count"] == 1

    async def test_a_budget_of_one_dead_letters_the_first_failure(self) -> None:
        deliveries, sink, recorder = await self._run_chain(declare=True, max_attempts=1)
        assert deliveries == 1
        assert len(sink.received) == 1
        assert len(recorder.published) == 1

    async def test_an_undeclared_chain_keeps_rejecting(self) -> None:
        """Without the chain the middleware cannot know a dead exchange.

        The reject stays, so the queue's own dead-letter setting decides;
        on a retry chain that is the loop, which is why the consumer
        declares the chain too.
        """
        deliveries, sink, recorder = await self._run_chain(declare=False)
        assert deliveries == LOOP_CAP
        assert len(sink.received) == LOOP_CAP - 1
        assert recorder.published == []


class TestTheMiddleware:
    async def test_an_early_attempt_is_not_routed(self) -> None:
        sink = _Sink()
        calls: list[str] = []

        async def route(queue: str, message: Any) -> bool:
            calls.append(queue)
            return True

        cls = make_dead_letter_middleware(sink, max_attempts=3, route=route)
        assert await _deliver(cls, _Message(rounds=1)) is True
        assert calls == []
        assert sink.received == []

    async def test_the_route_is_called_with_the_consumed_queue(self) -> None:
        sink = _Sink()
        calls: list[str] = []

        async def route(queue: str, message: Any) -> bool:
            calls.append(queue)
            return True

        cls = make_dead_letter_middleware(sink, max_attempts=1, route=route)
        assert await _deliver(cls, _Message(rounds=0), queue="audit") is False
        assert calls == ["audit"]
        assert len(sink.received) == 1

    async def test_a_route_that_fails_rejects_without_reporting(self) -> None:
        """Never acked without landing somewhere; retried next round."""
        sink = _Sink()

        async def route(queue: str, message: Any) -> bool:
            raise ConnectionError("broker gone")

        cls = make_dead_letter_middleware(sink, max_attempts=1, route=route)
        message = _Message(rounds=0)
        context = ContextRepo()

        async def call_next(_: Any) -> None:
            raise RuntimeError("boom")

        with _consuming(context, "orders.paid"), pytest.raises(ConnectionError):
            await cls(message, context=context).consume_scope(call_next, message)
        assert message.acked is False
        assert sink.received == []

    async def test_a_handler_instruction_is_not_a_failure(self) -> None:
        """``AckMessage`` is the handler settling the message itself."""
        sink = _Sink()
        calls: list[str] = []

        async def route(queue: str, message: Any) -> bool:
            calls.append(queue)
            return True

        cls = make_dead_letter_middleware(sink, max_attempts=1, route=route)
        message = _Message(rounds=5)
        context = ContextRepo()

        async def call_next(_: Any) -> None:
            raise AckMessage()

        with _consuming(context, "orders.paid"), pytest.raises(AckMessage):
            await cls(message, context=context).consume_scope(call_next, message)
        assert calls == []
        assert sink.received == []

    async def test_the_handler_exception_is_re_raised_after_the_ack(self) -> None:
        """Log, tracing and metrics still see the failure."""
        sink = _Sink()

        async def route(queue: str, message: Any) -> bool:
            return True

        cls = make_dead_letter_middleware(sink, max_attempts=1, route=route)
        message = _Message(rounds=0)
        context = ContextRepo()

        async def call_next(_: Any) -> None:
            raise RuntimeError("boom")

        with _consuming(context, "orders.paid"), pytest.raises(RuntimeError):
            await cls(message, context=context).consume_scope(call_next, message)
        assert message.acked is True


class TestTheDeadRoute:
    async def test_an_unknown_queue_is_not_routed(self) -> None:
        mq = MessageBroker.rabbitmq(AMQP_URL)
        recorder = _RabbitRecorder()
        object.__setattr__(mq, "broker", recorder)
        await mq.declare_retry_topology(_topology())
        assert await mq._route_to_dead("orders.paid.retry", _Message(1)) is False
        assert recorder.published == []
