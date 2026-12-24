"""Failure modes of the center: retries, locks, leaks and concurrency (#1266)."""

from __future__ import annotations

import asyncio
import logging
import time
import traceback
from collections.abc import Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select, update

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.exceptions import NotificationContentException
from tempest_fastapi_sdk.notifications import (
    BrokerNotificationDispatcher,
    DeliveryOutcomeEnum,
    DeliveryResult,
    DeliverySkipReasonEnum,
    NotificationDeliveryLog,
    NotificationJobSchema,
    NotificationMessage,
    NotificationProcessor,
    NotificationTexts,
    UserNotifier,
)
from tempest_fastapi_sdk.push import (
    DeviceRegistrationSchema,
    DeviceService,
    PushDeviceGoneError,
    PushPayloadSchema,
    PushPlatformEnum,
)
from tempest_fastapi_sdk.testing.fakes import FakePushDispatcher
from tests.notifications._app import (
    TEXTS,
    Delivery,
    Notice,
    NoticeUser,
    RecordingChannel,
    add_users,
)
from tests.notifications.test_delivery_log import NoticeDevice

SECRETS: tuple[str, ...] = ("481516", "tok-abc123", "123.456.789-00")
"""What the notifications below carry and no log line may repeat."""


async def _count(db: AsyncDatabaseManager, model: Any) -> int:
    """Count a table's rows.

    Args:
        db (AsyncDatabaseManager): The database.
        model (Any): The mapped class.

    Returns:
        int: How many rows.
    """
    async with db.get_session_context() as session:
        return len(list(await session.scalars(select(model))))


def _secret_job(user_id: UUID) -> NotificationJobSchema:
    """Build a job whose every text field is sensitive.

    Args:
        user_id (UUID): The recipient.

    Returns:
        NotificationJobSchema: The job.
    """
    return NotificationJobSchema(
        user_id=user_id,
        title=f"Seu código é {SECRETS[0]}",
        message=f"CPF {SECRETS[2]}",
        url=f"/reset?token={SECRETS[1]}",
        source={"cpf": SECRETS[2]},
    )


class _ProviderPayload(BaseModel):
    """What a channel of a service would send to its provider.

    Attributes:
        body (str): The text, too short to hold any of the secrets.
    """

    body: str = Field(max_length=3)


class _SlowChannel(RecordingChannel):
    """A channel that takes a while, as a provider does.

    Attributes:
        delay (float): Seconds each delivery takes.
    """

    delay: float = 0.3

    async def deliver(
        self, notification: NotificationMessage, /
    ) -> Sequence[DeliveryResult]:
        """Record the notification, then wait.

        Args:
            notification (NotificationMessage): What to deliver.

        Returns:
            Sequence[DeliveryResult]: One ``DELIVERED``.
        """
        results = await super().deliver(notification)
        await asyncio.sleep(self.delay)
        return results


class TestLockedRecipient:
    async def test_the_log_lets_its_caller_go(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The caller holds the user's row, which the log's foreign key needs."""
        (user_id,) = await add_users(db, None)
        log = NotificationDeliveryLog(db, Delivery, write_timeout=0.3)

        async with db.get_session_context() as session:
            await session.execute(
                update(NoticeUser)
                .where(NoticeUser.id == user_id)
                .values(email="changed@example.com")
            )
            started = time.monotonic()
            await log.record_skipped([user_id], channel="push", reason="X")
            elapsed = time.monotonic() - started
            assert await _count(db, Delivery) == 0

        assert elapsed < 2
        assert "after the commit" in caplog.text
        await asyncio.wait_for(log.drain(), 5)
        assert await _count(db, Delivery) == 1


class TestNothingLeaks:
    @pytest.mark.parametrize("strict", [False, True])
    async def test_a_refused_write(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture, strict: bool
    ) -> None:
        """The recipient does not exist: the insert fails, the text stays put."""
        job = _secret_job(uuid4())
        processor = NotificationProcessor(
            db=db,
            model=Notice,
            channels=[RecordingChannel("push")],
            delivery_log=NotificationDeliveryLog(db, Delivery),
        )

        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk"):
            if strict:
                with pytest.raises(Exception) as raised:
                    await processor.process(job)
                shown = "".join(traceback.format_exception(raised.value))
                assert raised.value.__context__ is None
            else:
                notifier = UserNotifier(processor)
                await notifier.dispatcher.dispatch(job)
                await notifier.drain()
                shown = caplog.text

        assert "foreign_key violation" in shown
        for secret in SECRETS:
            assert secret not in shown + caplog.text

    async def test_a_refused_log_row(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """``source`` is the application's data, and stays out of the log."""
        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk"):
            await NotificationDeliveryLog(db, Delivery).record_skipped(
                [uuid4()], channel="push", reason="X", source={"cpf": SECRETS[2]}
            )

        assert "not written" in caplog.text
        assert SECRETS[2] not in caplog.text

    async def test_a_refused_argument(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Pydantic quotes the rejected value too."""
        notifier = UserNotifier(NotificationProcessor(db=db, model=Notice))
        data: dict[str, Any] = {"code": 481516}

        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk"):
            sent = await notifier.notify(uuid4(), "Oi", "Tudo", data=data)

        assert sent is None
        assert "data.code" in caplog.text
        assert SECRETS[0] not in caplog.text

    async def test_a_channel_payload_that_does_not_validate(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A channel that builds a schema from the text must not log the text."""
        (user_id,) = await add_users(db, None)
        with pytest.raises(ValidationError) as raised:
            _ProviderPayload(body=SECRETS[2])
        processor = NotificationProcessor(
            db=db,
            model=Notice,
            channels=[RecordingChannel("sms", error=raised.value)],
        )

        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk"):
            await processor.process(_secret_job(user_id))

        assert "string_too_long" in caplog.text
        assert SECRETS[2] not in caplog.text


class TestTextOnTheDeliveringSide:
    async def test_an_outdated_worker_does_not_swallow_the_event(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The API knows the event, the worker's catalog does not yet."""
        (user_id,) = await add_users(db, None)
        published: list[dict[str, Any]] = []

        class _Publisher:
            async def publish(self, channel: str, message: dict[str, Any], /) -> None:
                published.append(message)

        await UserNotifier(
            dispatcher=BrokerNotificationDispatcher(_Publisher()),
            texts=NotificationTexts(TEXTS),
        ).notify(user_id, event="order.shipped", params={"number": 7}, strict=True)
        job = NotificationJobSchema.model_validate(published[0])
        old = {"pt-BR": {"other.title": "a", "other.body": "b"}}

        for texts in (NotificationTexts(old), None):
            with pytest.raises(NotificationContentException, match=r"order\.shipped"):
                await NotificationProcessor(
                    db=db, model=Notice, channels=[], texts=texts
                ).process(job)

        await NotificationProcessor(
            db=db, model=Notice, channels=[], texts=NotificationTexts(TEXTS)
        ).process(job)
        assert await _count(db, Notice) == 1

    @pytest.mark.parametrize("strict", [False, True])
    async def test_text_missing_only_in_the_default_language(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture, strict: bool
    ) -> None:
        """``default_locale`` was forgotten over an English-only catalog."""
        texts = NotificationTexts({"en-US": TEXTS["en-US"]})
        notifier = UserNotifier(NotificationProcessor(db=db, model=Notice, texts=texts))

        if strict:
            with pytest.raises(NotificationContentException, match="pt-BR"):
                await notifier.notify(
                    uuid4(), event="order.shipped", params={"number": 7}, strict=True
                )
            return
        with caplog.at_level(logging.ERROR):
            sent = await notifier.notify(
                uuid4(), event="order.shipped", params={"number": 7}
            )
        assert sent is None
        assert "default_locale" in caplog.text


class TestSameJobTwice:
    async def test_at_the_same_time(self, db: AsyncDatabaseManager) -> None:
        """Two workers get the same message at once: each channel sends once."""
        (user_id,) = await add_users(db, None)
        push, mail = _SlowChannel("push"), _SlowChannel("email")
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")
        workers = [
            NotificationProcessor(
                db=db,
                model=Notice,
                channels=[push, mail],
                delivery_log=NotificationDeliveryLog(db, Delivery),
            )
            for _ in range(3)
        ]

        await asyncio.gather(*(worker.process(job) for worker in workers))

        assert (len(push.seen), len(mail.seen)) == (1, 1)
        assert await _count(db, Delivery) == 2

    async def test_a_worker_that_died_half_way(
        self, db: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its reservation expires, and the next one finishes the job."""
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.processor.CLAIM_MARGIN_SECONDS", 0.2
        )
        (user_id,) = await add_users(db, None)
        push = RecordingChannel("push")
        hung = _SlowChannel("email")
        hung.delay = 60
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")

        def _worker(*channels: RecordingChannel) -> NotificationProcessor:
            return NotificationProcessor(
                db=db,
                model=Notice,
                channels=channels,
                delivery_log=NotificationDeliveryLog(db, Delivery, write_timeout=0.5),
                delivery_timeout=1,
            )

        dying = asyncio.create_task(_worker(push, hung).process(job))
        while await _count(db, Delivery) == 0:
            await asyncio.sleep(0.02)
        dying.cancel()
        with pytest.raises(asyncio.CancelledError):
            await dying

        mail = RecordingChannel("email")
        started = time.monotonic()
        await _worker(push, mail).process(job)

        assert (len(push.seen), len(mail.seen)) == (1, 1)
        assert 0.5 < time.monotonic() - started < 6

    async def test_the_reservation_leaves_no_trace(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Reserving is bookkeeping: ``updated_at`` still means a user's change."""
        (user_id,) = await add_users(db, None)
        processor = NotificationProcessor(
            db=db,
            model=Notice,
            channels=[RecordingChannel("push")],
            delivery_log=NotificationDeliveryLog(db, Delivery),
        )
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")

        await processor.process(job)
        async with db.get_session_context() as session:
            before = (await session.scalars(select(Notice))).one()
        await asyncio.sleep(1.1)
        await processor.process(job)
        async with db.get_session_context() as session:
            after = (await session.scalars(select(Notice))).one()

        assert after.claimed_until is None
        assert after.updated_at == before.updated_at

    async def test_a_deleted_notification_stops_the_wait(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The user deleted the row another worker was still delivering."""
        (user_id,) = await add_users(db, None)
        push = _SlowChannel("push")
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")
        processor = NotificationProcessor(
            db=db,
            model=Notice,
            channels=[push],
            delivery_log=NotificationDeliveryLog(db, Delivery),
        )
        await processor.process(job)
        async with db.get_session_context() as session:
            row = (await session.scalars(select(Notice))).one()
            row.claimed_until = row.created_at + timedelta(days=1)

        waiting = asyncio.create_task(processor.process(job))
        await asyncio.sleep(0.2)
        async with db.get_session_context() as session:
            await session.delete((await session.scalars(select(Notice))).one())

        await asyncio.wait_for(waiting, 5)
        assert len(push.seen) == 1

    async def test_a_channel_that_hangs_is_cut(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Without a limit it would outlive its own reservation."""
        (user_id,) = await add_users(db, None)
        hung = _SlowChannel("sms")
        hung.delay = 60
        with caplog.at_level(logging.ERROR):
            await asyncio.wait_for(
                NotificationProcessor(
                    db=db,
                    model=Notice,
                    channels=[hung],
                    delivery_log=NotificationDeliveryLog(db, Delivery),
                    delivery_timeout=0.2,
                ).process(
                    NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")
                ),
                5,
            )

        async with db.get_session_context() as session:
            (row,) = list(await session.scalars(select(Delivery)))
        assert (row.outcome, row.error_code) == ("failed", "UNEXPECTED_ERROR")

    async def test_a_channel_that_reports_nothing_is_a_skip(
        self, db: AsyncDatabaseManager
    ) -> None:
        """An empty answer left no row, so every redelivery called it again."""
        (user_id,) = await add_users(db, None)

        class _Silent(RecordingChannel):
            async def deliver(
                self, notification: NotificationMessage, /
            ) -> Sequence[DeliveryResult]:
                self.seen.append(notification)
                return []

        silent = _Silent("sms")
        processor = NotificationProcessor(
            db=db,
            model=Notice,
            channels=[silent],
            delivery_log=NotificationDeliveryLog(db, Delivery),
        )
        job = NotificationJobSchema(user_id=user_id, title="Oi", message="Tudo")
        await processor.process(job)
        await processor.process(job)

        assert len(silent.seen) == 1
        async with db.get_session_context() as session:
            (row,) = list(await session.scalars(select(Delivery)))
        assert (row.outcome, row.error_code) == (
            DeliveryOutcomeEnum.SKIPPED.value,
            DeliverySkipReasonEnum.NO_ADDRESS.value,
        )


class TestPruning:
    async def test_a_device_someone_else_already_deleted(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Two deliveries find the dead device; the slower one still reports."""
        (user_id,) = await add_users(db, None)

        class _Raced(BaseRepository[Any]):
            async def delete(self, id: Any) -> None:
                """Let another request win, then delete.

                Args:
                    id (Any): The device.
                """
                async with db.get_session_context() as other:
                    await BaseRepository(other, model=NoticeDevice).delete(id)
                await super().delete(id)

        async with db.get_session_context() as session:
            service = DeviceService(BaseRepository(session, model=NoticeDevice), [])
            for token in ("first-token-0123456789", "second-token-0123456789"):
                await service.register(
                    user_id,
                    DeviceRegistrationSchema(
                        platform=PushPlatformEnum.ANDROID, token=token
                    ),
                )

        transport = FakePushDispatcher(platforms={"android"})
        transport.fail_next(PushDeviceGoneError("gone", status_code=404))

        async with db.get_session_context() as session:
            result = await DeviceService(
                _Raced(session, model=NoticeDevice),
                [transport],
            ).notify_user(user_id, PushPayloadSchema(title="Oi"))

        assert (result.delivered, len(result.pruned)) == (1, 1)
        assert await _count(db, NoticeDevice) == 1


class TestBatchIsOneTransaction:
    async def test_a_bad_recipient_writes_nothing(
        self,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The last batch fails: the count in the log is the whole campaign."""
        users = await add_users(db, *[None] * 4)
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.delivery_log.INSERT_BATCH_SIZE", 2
        )

        with caplog.at_level(logging.ERROR):
            await NotificationDeliveryLog(db, Delivery).record_skipped(
                [*users, uuid4()], channel="push", reason="X"
            )

        assert "5 delivery record(s)" in caplog.text
        assert await _count(db, Delivery) == 0


class TestColumnLimits:
    def test_a_channel_name_longer_than_the_column(
        self, db: AsyncDatabaseManager
    ) -> None:
        """PostgreSQL would refuse every record of it."""
        with pytest.raises(ValueError, match="32"):
            NotificationProcessor(
                db=db, model=Notice, channels=[RecordingChannel("c" * 33)]
            )
        NotificationProcessor(
            db=db, model=Notice, channels=[RecordingChannel("c" * 32)]
        )

    async def test_a_long_kind(self, db: AsyncDatabaseManager) -> None:
        """Refused on a job, cut on a log row that never had one checked."""
        (user_id,) = await add_users(db, None)
        with pytest.raises(ValueError, match="64"):
            NotificationJobSchema(
                user_id=user_id, title="a", message="b", kind="k" * 65
            )

        log = NotificationDeliveryLog(db, Delivery)
        await log.record_skipped([user_id], channel="p", reason="X", kind="k" * 65)
        await log.record(
            user_id,
            "p",
            [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)],
            kind="k" * 65,
        )
        async with db.get_session_context() as session:
            kinds = list(await session.scalars(select(Delivery.kind)))
        assert kinds == ["k" * 64] * 2
