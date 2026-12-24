"""The recipe's worker against a real RabbitMQ: a failed write comes back."""

from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.notifications import (
    BrokerNotificationDispatcher,
    NotificationDeliveryLog,
    NotificationJobSchema,
    NotificationProcessor,
    UserNotifier,
)
from tempest_fastapi_sdk.queue import (
    ConsumerRetryPolicy,
    MessageBroker,
    RetryTopology,
    retry_queues,
)
from tempest_fastapi_sdk.tasks import DeadLetter
from tests.notifications._app import Delivery, Notice, NoticeUser, RecordingChannel

RECIPES: tuple[Path, ...] = (
    Path("docs/recipes/notifications.md"),
    Path("docs/recipes/notifications.en.md"),
)
"""Both languages of the recipe the worker below is taken from."""


class _Sink:
    """Keeps the dead letters.

    Attributes:
        letters (list[DeadLetter]): What gave up.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.letters: list[DeadLetter] = []

    async def record(self, letter: DeadLetter) -> None:
        """Keep one.

        Args:
            letter (DeadLetter): The dead letter.
        """
        self.letters.append(letter)


@pytest.mark.parametrize("page", RECIPES, ids=lambda page: page.name)
def test_the_recipe_subscribes_to_the_retry_topology(page: Path) -> None:
    """A plain subscription rejects without requeue and the broker discards."""
    lines = page.read_text(encoding="utf-8").splitlines()
    subscriptions = [line for line in lines if line.strip().startswith("@broker.on(")]

    assert [line.strip() for line in subscriptions] == ["@broker.on(TOPOLOGY)"]


@pytest.mark.docker
async def test_a_failed_write_is_tried_again(
    db: AsyncDatabaseManager, amqp_url: str
) -> None:
    """The inbox refuses the row once; the retry stores and delivers it."""
    suffix = uuid4().hex[:8]
    topology: RetryTopology = retry_queues(
        f"notifications.{suffix}",
        ConsumerRetryPolicy(max_attempts=4, delay_ms=300),
        retry_exchange=f"notifications.retry.{suffix}",
        main_exchange=f"notifications.main.{suffix}",
        dead_exchange=f"notifications.dead.{suffix}",
    )
    push, sink, attempts = RecordingChannel("push"), _Sink(), 0
    processor = NotificationProcessor(
        db=db,
        model=Notice,
        channels=[push],
        delivery_log=NotificationDeliveryLog(db, Delivery),
    )
    user_id = uuid4()
    refused = asyncio.Event()
    broker = MessageBroker.rabbitmq(amqp_url)
    broker.dead_letter(sink, max_attempts=4)

    @broker.on(topology)
    async def deliver(job: NotificationJobSchema) -> None:
        nonlocal attempts
        attempts += 1
        try:
            await processor.process(job)
        except Exception:
            refused.set()
            raise

    await broker.connect()
    try:
        sent = await UserNotifier(
            dispatcher=BrokerNotificationDispatcher(broker, channel=topology.channel)
        ).notify(user_id, "Oi", "Tudo", strict=True)
        await asyncio.wait_for(refused.wait(), 10)
        async with db.get_session_context() as session:
            session.add(
                NoticeUser(id=user_id, email="late@example.com", hashed_password="x")
            )
        async with asyncio.timeout(10):
            while not push.seen:
                await asyncio.sleep(0.05)
    finally:
        await broker.disconnect()

    async with db.get_session_context() as session:
        (row,) = list(await session.scalars(select(Notice)))
    assert row.id == sent
    assert attempts >= 2
    assert sink.letters == []
