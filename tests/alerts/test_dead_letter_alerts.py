"""Tests for the worker alert: a task or a consumer that failed terminally (#1053).

The end-to-end cases go through a real ``TaskQueue`` over TaskIQ's in-memory
broker and a real ``MessageBroker`` over FastStream's ``TestRabbitBroker``,
because the alert rides the dead-letter middleware and that is the path a
service gets.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from faststream.rabbit import RabbitBroker, TestRabbitBroker
from sqlalchemy import select
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.alerts import (
    UNNAMED_DEAD_LETTER,
    AlertingDeadLetterSink,
    AlertNotifier,
    AlertSchema,
    AlertSourceEnum,
    EmailAlertChannel,
    dead_letter_alert,
    static_recipients,
)
from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.queue import MessageBroker
from tempest_fastapi_sdk.tasks import (
    DbDeadLetterSink,
    DeadLetter,
    TaskQueue,
    make_dead_letter_model,
)
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils

_DeadLetterModel = make_dead_letter_model(
    tablename="dl_alert_test", class_name="DlAlertTestModel"
)

SECRET_MESSAGE: str = "falhou para ana@example.com token=abc123secret"


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager]:
    """Yield an in-memory database with the dead-letter table.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


def _notifier(mailer: FakeEmailUtils, *, max_per_window: int = 20) -> AlertNotifier:
    """Build a notifier that e-mails ``mailer``.

    Args:
        mailer (FakeEmailUtils): Collects the alerts.
        max_per_window (int): Ceiling per source.

    Returns:
        AlertNotifier: The notifier.
    """
    return AlertNotifier(
        EmailAlertChannel(mailer),
        static_recipients(["ops@example.test"]),
        max_per_window=max_per_window,
    )


def _failed(name: str = "jobs:fail", message: str = SECRET_MESSAGE) -> DeadLetter:
    """Build a dead letter whose exception carries a real traceback.

    Args:
        name (str): Task name.
        message (str): Exception message.

    Returns:
        DeadLetter: The record.
    """
    try:
        raise RuntimeError(message)
    except RuntimeError as exc:
        return DeadLetter(
            task_name=name,
            task_id="t-1",
            exception=exc,
            retries=3,
            args=["ana@example.com"],
            kwargs={"content": "texto do aluno"},
        )


class TestDeadLetterAlert:
    """What :func:`dead_letter_alert` puts in, and what it leaves out."""

    def test_task_title_fingerprint_and_details(self) -> None:
        """A task alert names the task, the id, the attempts and the type."""
        alert = dead_letter_alert(_failed())
        assert alert.source == AlertSourceEnum.TASK_FAILURE
        assert alert.title == "Task jobs:fail failed: RuntimeError"
        assert alert.details == {
            "task_name": "jobs:fail",
            "task_id": "t-1",
            "retries": "3",
            "exception": "RuntimeError",
        }
        assert alert.traceback
        assert alert.traceback[-1].endswith(" in _failed")

    def test_consumer_labels_channel_and_message_id(self) -> None:
        """A consumer alert reads ``task_name`` as the channel."""
        alert = dead_letter_alert(
            _failed("orders.paid"), source=AlertSourceEnum.CONSUMER_FAILURE
        )
        assert alert.title == "Consumer orders.paid failed: RuntimeError"
        assert alert.details["channel"] == "orders.paid"
        assert alert.details["message_id"] == "t-1"

    def test_the_fingerprint_splits_by_source_name_and_type(self) -> None:
        """Same task + type deduplicates; another task or source does not."""
        same = dead_letter_alert(_failed(message="other text")).fingerprint
        assert dead_letter_alert(_failed()).fingerprint == same
        assert dead_letter_alert(_failed("jobs:other")).fingerprint != same
        consumer = dead_letter_alert(
            _failed(), source=AlertSourceEnum.CONSUMER_FAILURE
        ).fingerprint
        assert consumer != same

    def test_the_message_is_redacted_and_arguments_stay_out(self) -> None:
        """No e-mail, no token, no argument, no body in the alert."""
        text = dead_letter_alert(_failed()).model_dump_json()
        assert "ana@example.com" not in text
        assert "abc123secret" not in text
        assert "texto do aluno" not in text

    def test_an_unnamed_dead_letter_still_alerts(self) -> None:
        """An undecodable message has no task name; the label stands in."""
        alert = dead_letter_alert(
            DeadLetter(task_name="", task_id="", exception=ValueError("x"), retries=0)
        )
        assert UNNAMED_DEAD_LETTER in alert.title
        assert alert.details["task_id"] == "-"

    def test_a_request_source_is_refused(self) -> None:
        """The API and app sources are not a dead letter's."""
        with pytest.raises(ValueError, match="TASK_FAILURE or CONSUMER_FAILURE"):
            dead_letter_alert(_failed(), source=AlertSourceEnum.API_SERVER_ERROR)
        with pytest.raises(ValueError, match="TASK_FAILURE or CONSUMER_FAILURE"):
            AlertingDeadLetterSink(
                _notifier(FakeEmailUtils()), source=AlertSourceEnum.APP_ERROR
            )


class TestTaskPath:
    """A real task that exhausts its attempts."""

    async def test_one_mail_per_fingerprint_and_the_row_is_written(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Three failures of one task: three rows, one e-mail, no secret."""
        mailer = FakeEmailUtils()
        tq = TaskQueue(InMemoryBroker())
        tq.dead_letter(
            AlertingDeadLetterSink(
                _notifier(mailer),
                source=AlertSourceEnum.TASK_FAILURE,
                inner=DbDeadLetterSink(db, _DeadLetterModel),
            )
        )

        @tq.task(name="jobs:fail")
        async def fail(email: str) -> None:
            """Fail with personal data in the message.

            Args:
                email (str): Goes into the message.

            Raises:
                RuntimeError: Always.
            """
            raise RuntimeError(f"falhou para {email} token=abc123secret")

        await tq.connect()
        for _ in range(3):
            await (await fail.enqueue("ana@example.com")).wait_result()
        await tq.disconnect()

        async with db.get_session_context() as session:
            rows = (await session.execute(select(_DeadLetterModel))).scalars().all()
        assert len(rows) == 3
        assert len(mailer.outbox) == 1
        sent = mailer.outbox[0]
        assert sent.subject == "[ALERT] Task jobs:fail failed: RuntimeError"
        assert "ana@example.com" not in sent.subject + sent.body
        assert "abc123secret" not in sent.subject + sent.body
        assert "in fail" in sent.body

    async def test_a_task_flood_cannot_silence_an_api_alert(self) -> None:
        """Twenty task failures spend the task ceiling, not the API's."""
        mailer = FakeEmailUtils()
        notifier = _notifier(mailer, max_per_window=3)
        sink = AlertingDeadLetterSink(notifier)
        for index in range(20):
            await sink(_failed(f"jobs:{index}"))
        delivered = await notifier.notify(
            AlertSchema(
                source=AlertSourceEnum.API_SERVER_ERROR,
                fingerprint="api-500",
                title="500 GET /x: RuntimeError",
                summary="boom",
            )
        )
        assert delivered is True
        assert len(mailer.outbox) == 4


class TestConsumerPath:
    """A real FastStream consumer that fails terminally."""

    async def test_consumer_failure_alerts_and_is_stored(
        self, db: AsyncDatabaseManager
    ) -> None:
        """One terminal failure: one row, one e-mail, no body, no secret.

        ``TestRabbitBroker`` hands the handler's exception back to
        ``publish``; a real broker settles the message instead.
        """
        mailer = FakeEmailUtils()
        broker = RabbitBroker("amqp://guest:guest@localhost:5672/")
        mq = MessageBroker(broker)
        mq.dead_letter(
            AlertingDeadLetterSink(
                _notifier(mailer),
                source=AlertSourceEnum.CONSUMER_FAILURE,
                inner=DbDeadLetterSink(db, _DeadLetterModel, store_arguments=False),
            ),
            max_attempts=1,
        )
        handled = asyncio.Event()

        @mq.on("orders.paid")
        async def handle(event: dict[str, str]) -> None:
            """Fail with personal data in the message.

            Args:
                event (dict[str, str]): The event.

            Raises:
                RuntimeError: Always.
            """
            handled.set()
            raise RuntimeError(f"falhou para {event['email']} token=abc123secret")

        async with TestRabbitBroker(broker):
            await mq.connect()
            with pytest.raises(RuntimeError):
                await mq.publish("orders.paid", {"email": "ana@example.com"})
            await asyncio.wait_for(handled.wait(), timeout=1.0)
            await mq.disconnect()

        async with db.get_session_context() as session:
            rows = (await session.execute(select(_DeadLetterModel))).scalars().all()
        assert len(rows) == 1
        assert rows[0].task_name == "orders.paid"
        assert rows[0].kwargs == {}
        assert "ana@example.com" not in rows[0].error
        assert len(mailer.outbox) == 1
        sent = mailer.outbox[0]
        assert sent.subject.startswith("[ALERT] Consumer orders.paid failed")
        assert "source: consumer_failure" in sent.body
        assert "ana@example.com" not in sent.subject + sent.body
        assert "abc123secret" not in sent.subject + sent.body


class TestNeitherStepStopsTheOther:
    """Storing and alerting fail independently."""

    async def test_an_inner_failure_still_alerts_and_re_raises(self) -> None:
        """The row could not be written; the admin still hears of it."""
        mailer = FakeEmailUtils()

        async def broken(dead_letter: DeadLetter, /) -> None:
            """Fail to store.

            Args:
                dead_letter (DeadLetter): Ignored.

            Raises:
                ConnectionError: Always.
            """
            raise ConnectionError("db down")

        sink = AlertingDeadLetterSink(_notifier(mailer), inner=broken)
        with pytest.raises(ConnectionError):
            await sink(_failed())
        assert len(mailer.outbox) == 1

    async def test_a_mail_failure_still_writes_the_row(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The SMTP server is down; the row is written and nothing raises."""
        mailer = FakeEmailUtils()
        mailer.fail_next(ConnectionError("smtp down"))
        sink = AlertingDeadLetterSink(
            _notifier(mailer), inner=DbDeadLetterSink(db, _DeadLetterModel)
        )
        await sink(_failed())
        async with db.get_session_context() as session:
            rows = (await session.execute(select(_DeadLetterModel))).scalars().all()
        assert len(rows) == 1
        assert mailer.outbox == []
