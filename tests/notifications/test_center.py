"""One ``notify`` reaches the inbox and every channel, independently."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.exceptions import (
    IntegrationDisabledException,
    NotificationContentException,
)
from tempest_fastapi_sdk.notifications import (
    BrokerNotificationDispatcher,
    NotificationDeliveryLog,
    NotificationJobSchema,
    NotificationProcessor,
    NotificationTexts,
    UserNotifier,
)
from tests.notifications._app import (
    TEXTS,
    Delivery,
    IntDelivery,
    IntNotice,
    Notice,
    NoticeUser,
    RecordingChannel,
    add_int_users,
    add_users,
)


async def _rows(db: AsyncDatabaseManager, model: Any) -> list[Any]:
    """Read every row of a table.

    Args:
        db (AsyncDatabaseManager): The database.
        model (Any): The mapped class.

    Returns:
        list[Any]: The rows.
    """
    async with db.get_session_context() as session:
        return list(await session.scalars(select(model)))


def _processor(
    db: AsyncDatabaseManager, *channels: RecordingChannel, **options: Any
) -> NotificationProcessor:
    """Build a processor over the UUID tables, with texts and a log.

    Args:
        db (AsyncDatabaseManager): The database.
        *channels (RecordingChannel): The channels.
        **options (Any): Overrides for the constructor.

    Returns:
        NotificationProcessor: The processor under test.
    """
    options.setdefault("delivery_log", NotificationDeliveryLog(db, Delivery))
    options.setdefault("texts", NotificationTexts(TEXTS))
    return NotificationProcessor(db=db, model=Notice, channels=channels, **options)


class TestNotify:
    async def test_stores_delivers_and_records(self, db: AsyncDatabaseManager) -> None:
        """The happy path, with a ready-made text."""
        (user_id,) = await add_users(db, None)
        push, mail = RecordingChannel("push"), RecordingChannel("email")
        notifier = UserNotifier(_processor(db, push, mail))

        sent = await notifier.notify(
            user_id,
            "Oi",
            "Tudo certo",
            kind="order",
            url="/orders/1",
            data={"order_id": "1"},
            source={"job": "test"},
        )
        await notifier.drain()

        (row,) = await _rows(db, Notice)
        assert (row.id, row.title, row.url, row.read_at) == (
            sent,
            "Oi",
            "/orders/1",
            None,
        )
        assert [m.message for m in (*push.seen, *mail.seen)] == ["Tudo certo"] * 2
        log = await _rows(db, Delivery)
        assert {(r.channel, r.outcome, r.kind, r.notification_id) for r in log} == {
            ("push", "delivered", "order", sent),
            ("email", "delivered", "order", sent),
        }
        assert log[0].source == {"job": "test"}

    async def test_each_reader_gets_their_language(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The same event is Portuguese for one user and English for another."""
        brazilian, american, unknown = await add_users(db, "pt-BR", "en-US", "ja")

        async def locale_of(user_id: Any) -> str | None:
            async with db.get_session_context() as session:
                user = await session.get(NoticeUser, user_id)
                return user.locale if user else None

        push = RecordingChannel("push")
        notifier = UserNotifier(_processor(db, push, locale_of=locale_of))
        for user_id in (brazilian, american, unknown):
            await notifier.notify(user_id, event="order.shipped", params={"number": 7})
        await notifier.drain()

        assert {m.user_id: m.message for m in push.seen} == {
            brazilian: "O pedido 7 saiu para entrega.",
            american: "Order 7 is on its way.",
            unknown: "O pedido 7 saiu para entrega.",
        }

    async def test_an_event_without_text_is_only_a_signal(
        self, db: AsyncDatabaseManager
    ) -> None:
        """It refreshes the open tab, and nobody reads it."""
        (user_id,) = await add_users(db, None)
        stream = RecordingChannel("sse", delivers_signals=True)
        push = RecordingChannel("push")
        notifier = UserNotifier(_processor(db, stream, push))

        await notifier.notify(user_id, event="cart.changed")
        await notifier.drain()

        assert [(m.event, m.title, m.is_signal) for m in stream.seen] == [
            ("cart.changed", None, True)
        ]
        assert push.seen == []
        assert await _rows(db, Notice) == []
        (log,) = await _rows(db, Delivery)
        assert (log.channel, log.notification_id) == ("sse", None)

    async def test_integer_keyed_users(self, db: AsyncDatabaseManager) -> None:
        """The whole center works when the user key is an integer."""
        (user_id,) = await add_int_users(db, 1)
        push = RecordingChannel("push")
        processor = NotificationProcessor(
            db=db,
            model=IntNotice,
            channels=[push],
            delivery_log=NotificationDeliveryLog(db, IntDelivery),
        )
        notifier = UserNotifier(processor)

        await notifier.notify(user_id, "Oi", "Tudo certo")
        await notifier.drain()

        (row,) = await _rows(db, IntNotice)
        (log,) = await _rows(db, IntDelivery)
        assert row.user_id == log.user_id == push.seen[0].user_id == user_id


class TestRefusals:
    async def test_never_raises_by_default(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A missing parameter is logged, and the braces reach nobody."""
        (user_id,) = await add_users(db, None)
        push = RecordingChannel("push")
        notifier = UserNotifier(_processor(db, push))

        with caplog.at_level(logging.ERROR):
            sent = await notifier.notify(user_id, event="order.shipped")
        await notifier.drain()

        assert sent is None
        assert push.seen == []
        assert await _rows(db, Notice) == []
        assert "was not sent" in caplog.text

    @pytest.mark.parametrize(
        ("call", "detail"),
        [
            ({"event": "order.shipped"}, {"missing_params": ["number"]}),
            ({"event": "order.unknown"}, {"event": "order.unknown"}),
            ({"event": "order.half"}, {"missing_text": ["order.half.body"]}),
            ({"title": "só título"}, {}),
            ({}, {}),
            (
                {"title": "a", "message": "b", "event": "order.shipped"},
                {"event": "order.shipped"},
            ),
        ],
    )
    async def test_strict_raises(
        self, db: AsyncDatabaseManager, call: dict[str, Any], detail: dict[str, Any]
    ) -> None:
        """A person sending by hand is told what is wrong."""
        notifier = UserNotifier(_processor(db))

        with pytest.raises(NotificationContentException) as raised:
            await notifier.notify(uuid4(), strict=True, **call)

        assert detail.items() <= raised.value.details.items()
        assert raised.value.status_code == 422

    def test_needs_exactly_one_way_out(self, db: AsyncDatabaseManager) -> None:
        """A processor or a dispatcher, not both and not neither."""
        with pytest.raises(ValueError, match="one of the two"):
            UserNotifier()


class TestChannels:
    async def test_one_failure_does_not_stop_the_others(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The broken channel is recorded; the inbox and the rest go on."""
        (user_id,) = await add_users(db, None)
        broken = RecordingChannel("push", error=RuntimeError("boom"))
        off = RecordingChannel("sms", error=IntegrationDisabledException("sms"))
        mail = RecordingChannel("email")
        notifier = UserNotifier(_processor(db, broken, off, mail))

        await notifier.notify(user_id, "Oi", "Tudo certo")
        await notifier.drain()

        assert len(mail.seen) == 1
        assert len(await _rows(db, Notice)) == 1
        assert {
            r.channel: (r.outcome, r.error_code) for r in await _rows(db, Delivery)
        } == {
            "push": ("failed", "UNEXPECTED_ERROR"),
            "sms": ("skipped", "INTEGRATION_DISABLED"),
            "email": ("delivered", None),
        }

    async def test_absent_and_unwanted_channels(self, db: AsyncDatabaseManager) -> None:
        """Asking for a channel the service lacks is a recorded skip."""
        (user_id,) = await add_users(db, None)
        push, mail = RecordingChannel("push"), RecordingChannel("email")
        notifier = UserNotifier(_processor(db, push, mail))

        await notifier.notify(user_id, "Oi", "Tudo", channels=["push", "sse"])
        await notifier.drain()

        assert len(push.seen) == 1
        assert mail.seen == []
        assert {
            r.channel: (r.outcome, r.error_code) for r in await _rows(db, Delivery)
        } == {
            "push": ("delivered", None),
            "sse": ("skipped", "CHANNEL_NOT_CONFIGURED"),
        }

    async def test_opt_out_by_kind(self, db: AsyncDatabaseManager) -> None:
        """An opted-out channel is skipped; the inbox still has the item."""

        class Preferences:
            """Refuses marketing on push, and breaks on e-mail."""

            async def allows(self, user_id: Any, kind: str, channel: str, /) -> bool:
                """Answer for one channel.

                Args:
                    user_id (Any): The recipient.
                    kind (str): The category.
                    channel (str): The channel.

                Returns:
                    bool: Whether it may be used.

                Raises:
                    RuntimeError: On e-mail.
                """
                if channel == "email":
                    raise RuntimeError("preferences are down")
                return not (kind == "marketing" and channel == "push")

        (user_id,) = await add_users(db, None)
        push, mail = RecordingChannel("push"), RecordingChannel("email")
        notifier = UserNotifier(_processor(db, push, mail, preferences=Preferences()))

        await notifier.notify(user_id, "Oferta", "50%", kind="marketing")
        await notifier.drain()

        assert push.seen == []
        assert mail.seen == []
        assert len(await _rows(db, Notice)) == 1
        assert {
            r.channel: (r.outcome, r.error_code) for r in await _rows(db, Delivery)
        } == {
            "push": ("skipped", "OPTED_OUT"),
            "email": ("failed", "UNEXPECTED_ERROR"),
        }

    def test_names_must_be_unique(self, db: AsyncDatabaseManager) -> None:
        """Two channels with one name could not be told apart in the log."""
        with pytest.raises(ValueError, match="unique"):
            _processor(db, RecordingChannel("push"), RecordingChannel("push"))


class _Broker:
    """A broker double that keeps the published messages.

    Attributes:
        messages (list[tuple[str, dict[str, Any]]]): Queue and body.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.messages: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, channel: str, message: dict[str, Any]) -> None:
        """Keep one message.

        Args:
            channel (str): The queue.
            message (dict[str, Any]): The body.
        """
        self.messages.append((channel, message))


class TestBroker:
    async def test_the_job_survives_the_queue(self, db: AsyncDatabaseManager) -> None:
        """API publishes JSON; the worker rebuilds and processes it."""
        (user_id,) = await add_users(db, None)
        broker, push = _Broker(), RecordingChannel("push")
        notifier = UserNotifier(
            dispatcher=BrokerNotificationDispatcher(broker),
            texts=NotificationTexts(TEXTS),
        )

        sent = await notifier.notify(
            user_id, event="order.shipped", params={"number": 7}
        )
        ((queue, body),) = broker.messages
        assert (queue, body["user_id"]) == ("notifications", str(user_id))
        await _processor(db, push).process(NotificationJobSchema.model_validate(body))

        (row,) = await _rows(db, Notice)
        assert (row.id, row.message) == (sent, "O pedido 7 saiu para entrega.")

    async def test_a_redelivery_finishes_only_what_is_missing(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The worker died between the push and the e-mail."""
        (user_id,) = await add_users(db, None)
        push, mail = RecordingChannel("push"), RecordingChannel("email")
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")

        await _processor(db, push).process(job)
        await _processor(db, push, mail).process(job)
        await _processor(db, push, mail).process(job)

        assert (len(push.seen), len(mail.seen)) == (1, 1)
        assert len(await _rows(db, Notice)) == 1

    async def test_without_a_log_a_redelivery_sends_nothing(
        self, db: AsyncDatabaseManager
    ) -> None:
        """With nothing to ask, a duplicate push is the worse mistake."""
        (user_id,) = await add_users(db, None)
        push = RecordingChannel("push")
        processor = _processor(db, push, delivery_log=None)
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")

        await processor.process(job)
        await processor.process(job)

        assert len(push.seen) == 1

    async def test_integer_and_uuid_keys_keep_their_type(self) -> None:
        """JSON does not turn an integer key into something else."""
        for user_id in (42, UUID("2f1b0f1e-0f4a-4e35-9a5f-2c8a2f9a1234")):
            job = NotificationJobSchema(user_id=user_id, title="a", message="b")
            back = NotificationJobSchema.model_validate(job.model_dump(mode="json"))
            assert back == job
            assert type(back.user_id) is type(user_id)
