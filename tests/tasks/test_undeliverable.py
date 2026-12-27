"""A message the worker cannot run is dead-lettered and acknowledged (#1035).

TaskIQ's ``Receiver.callback`` returns without acknowledging when the body
does not decode or names a task the worker never registered. These tests
drive the real ``Receiver.listen`` over a broker whose ``listen`` yields
ackable messages, the way ``AioPikaBroker`` and ``RedisStreamBroker`` do.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable

import pytest
from taskiq import AckableMessage, AsyncBroker, BrokerMessage, TaskiqMessage
from taskiq.receiver import Receiver

from tempest_fastapi_sdk.tasks import (
    DeadLetter,
    TaskQueue,
    UnknownTaskError,
    install_undeliverable_guard,
)


class ListBroker(AsyncBroker):
    """Broker whose ``listen`` yields a fixed list of messages, then ends."""

    def __init__(self, messages: list[bytes | AckableMessage]) -> None:
        """Keep ``messages`` for :meth:`listen`.

        Args:
            messages (list[bytes | AckableMessage]): What ``listen`` yields.
        """
        super().__init__()
        self.messages: list[bytes | AckableMessage] = messages

    async def kick(self, message: BrokerMessage) -> None:
        """Drop ``message``; these tests only consume.

        Args:
            message (BrokerMessage): The message a producer sent.
        """

    async def listen(self) -> AsyncGenerator[bytes | AckableMessage, None]:
        """Yield every message, in order.

        Yields:
            bytes | AckableMessage: The next message.
        """
        for message in self.messages:
            yield message


def body(task_name: str, task_id: str = "id-1") -> bytes:
    """Return a JSON-formatted TaskIQ message for ``task_name``.

    Args:
        task_name (str): The task the message names.
        task_id (str): The invocation id.

    Returns:
        bytes: The wire body.
    """
    message: TaskiqMessage = TaskiqMessage(
        task_id=task_id,
        task_name=task_name,
        labels={},
        args=[1],
        kwargs={"k": "v"},
    )
    return ListBroker([]).formatter.dumps(message).message


def ackable(name: str, data: bytes, acked: list[str]) -> AckableMessage:
    """Return a message whose ``ack`` records ``name`` in ``acked``.

    Args:
        name (str): The label recorded on acknowledgement.
        data (bytes): The message body.
        acked (list[str]): Where acknowledgements are recorded.

    Returns:
        AckableMessage: The message.
    """

    async def ack() -> None:
        acked.append(name)

    return AckableMessage(data=data, ack=ack)


async def consume(broker: AsyncBroker) -> None:
    """Run TaskIQ's receiver until ``broker.listen`` is exhausted.

    Args:
        broker (AsyncBroker): The broker to consume from.
    """
    receiver: Receiver = Receiver(broker, run_startup=False)
    await asyncio.wait_for(receiver.listen(asyncio.Event()), timeout=5.0)


def queue_with(
    messages: Callable[[list[str]], list[bytes | AckableMessage]],
) -> tuple[TaskQueue, list[str], list[str]]:
    """Build a queue over a :class:`ListBroker` with one registered task.

    Args:
        messages (Callable[[list[str]], list[bytes | AckableMessage]]):
            Builds the messages from the acknowledgement log.

    Returns:
        tuple[TaskQueue, list[str], list[str]]: The queue, the
        acknowledgement log and the log of task runs.
    """
    acked: list[str] = []
    ran: list[str] = []
    tq: TaskQueue = TaskQueue(ListBroker(messages(acked)))

    @tq.task(name="probe:ok")
    async def ok(value: int, k: str) -> None:
        ran.append(f"{value}:{k}")

    return tq, acked, ran


class TestTaskQueueSettlesUndeliverable:
    async def test_bad_body_and_unknown_task_are_acked_and_dead_lettered(
        self,
    ) -> None:
        tq, acked, ran = queue_with(
            lambda acked: [
                ackable("garbage", b"{not json", acked),
                ackable("unknown", body("probe:renamed", "id-9"), acked),
                ackable("ok", body("probe:ok"), acked),
            ]
        )
        letters: list[DeadLetter] = []

        async def sink(letter: DeadLetter) -> None:
            letters.append(letter)

        tq.dead_letter(sink)
        await consume(tq.broker)

        assert sorted(acked) == ["garbage", "ok", "unknown"]
        assert ran == ["1:v"]
        assert [letter.task_name for letter in letters] == ["", "probe:renamed"]
        garbage, unknown = letters
        assert garbage.retries == 0
        assert garbage.task_id == ""
        assert isinstance(unknown.exception, UnknownTaskError)
        assert unknown.exception.task_name == "probe:renamed"
        assert unknown.task_id == "id-9"
        assert (unknown.args, unknown.kwargs, unknown.retries) == ([1], {"k": "v"}, 0)

    async def test_unreadable_body_acked_without_a_sink(self) -> None:
        tq, acked, _ = queue_with(
            lambda acked: [
                ackable("garbage", b"\xff", acked),
                ackable("bad-json", b"{not json", acked),
            ]
        )
        await consume(tq.broker)
        assert sorted(acked) == ["bad-json", "garbage"]

    async def test_unknown_task_left_pending_without_a_sink(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        tq, acked, _ = queue_with(
            lambda acked: [
                *(
                    ackable(f"gone-{n}", body("probe:gone", f"id-{n}"), acked)
                    for n in range(3)
                ),
                ackable("other", body("probe:other"), acked),
            ]
        )
        with caplog.at_level(logging.WARNING, logger="tempest_workers.tasks"):
            await consume(tq.broker)

        assert acked == []
        warnings: list[str] = [
            record.getMessage()
            for record in caplog.records
            if record.name == "tempest_workers.tasks"
            and "no dead-letter sink is set" in record.getMessage()
        ]
        assert len(warnings) == 2
        assert sum("'probe:gone'" in text for text in warnings) == 1

    async def test_sink_added_after_install_is_seen(self) -> None:
        tq, acked, _ = queue_with(
            lambda acked: [ackable("unknown", body("probe:gone"), acked)]
        )
        letters: list[DeadLetter] = []

        async def sink(letter: DeadLetter) -> None:
            letters.append(letter)

        tq.dead_letter(sink)
        await consume(tq.broker)
        assert acked == ["unknown"]
        assert [letter.task_name for letter in letters] == ["probe:gone"]

    async def test_failing_sink_still_acks(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        tq, acked, _ = queue_with(
            lambda acked: [ackable("unknown", body("probe:gone"), acked)]
        )

        async def broken(letter: DeadLetter) -> None:
            raise RuntimeError("sink down")

        tq.dead_letter(broken)
        with caplog.at_level(logging.WARNING, logger="tempest_workers.tasks"):
            await consume(tq.broker)

        assert acked == ["unknown"]
        assert "Dead-letter sink failed for undeliverable task 'probe:gone'" in (
            caplog.text
        )

    async def test_sync_ack_and_plain_bytes(self) -> None:
        acked: list[str] = []
        broker: ListBroker = ListBroker(
            [
                AckableMessage(data=b"nope", ack=lambda: acked.append("sync")),
                b"also not json",
            ]
        )
        letters: list[DeadLetter] = []

        async def sink(letter: DeadLetter) -> None:
            letters.append(letter)

        install_undeliverable_guard(broker, [sink])
        await consume(broker)

        assert acked == ["sync"]
        assert len(letters) == 2


class TestReceiverAloneLeavesThemPending:
    """Pin the upstream behavior the guard exists for.

    If TaskIQ starts acknowledging these itself, this fails and the guard
    can be reconsidered.
    """

    async def test_receiver_without_guard_does_not_ack(self) -> None:
        from importlib.metadata import version

        from packaging.version import Version

        acked: list[str] = []
        broker: ListBroker = ListBroker(
            [
                ackable("garbage", b"{not json", acked),
                ackable("unknown", body("probe:gone"), acked),
            ]
        )
        await consume(broker)
        if Version(version("taskiq")) >= Version("0.13.0"):
            assert acked == ["garbage", "unknown"]
        else:
            assert acked == []
