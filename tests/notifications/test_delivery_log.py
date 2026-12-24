"""The delivery log records every attempt and never gets in the way (#1193)."""

from __future__ import annotations

import logging
from datetime import timedelta
from enum import Enum
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event, func, inspect, select

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.db import make_device_token_model, purge_older_than
from tempest_fastapi_sdk.notifications import (
    DeliveryOutcomeEnum,
    DeliveryResult,
    DeliverySkipReasonEnum,
    NotificationDeliveryLog,
    NotificationProcessor,
    PushNotificationChannel,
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
from tempest_fastapi_sdk.utils.datetime import utcnow
from tests.notifications._app import (
    TABLES,
    Delivery,
    IntDelivery,
    Notice,
    add_users,
)

NoticeDevice = make_device_token_model(
    user_table="notice_users", tablename="notice_devices", class_name="NoticeDevice"
)
TABLES.append(NoticeDevice.__table__)

ANDROID_TOKEN: str = "android-secret-token-0123456789-abcdefghij"
IOS_TOKEN: str = "ios-secret-token-0123456789-abcdefghij"


async def _log_rows(db: AsyncDatabaseManager) -> list[Any]:
    """Read the whole log.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        list[Any]: The rows.
    """
    async with db.get_session_context() as session:
        return list(await session.scalars(select(Delivery)))


async def _register(db: AsyncDatabaseManager, user_id: UUID, *tokens: str) -> None:
    """Register one phone per token.

    Args:
        db (AsyncDatabaseManager): The database.
        user_id (UUID): The owner.
        *tokens (str): Tokens; one starting with ``ios`` is an iPhone.
    """
    async with db.get_session_context() as session:
        service = DeviceService(BaseRepository(session, model=NoticeDevice), [])
        for token in tokens:
            await service.register(
                user_id,
                DeviceRegistrationSchema(
                    platform=(
                        PushPlatformEnum.IOS
                        if token.startswith("ios")
                        else PushPlatformEnum.ANDROID
                    ),
                    token=token,
                ),
            )


class TestPushFanOut:
    async def test_records_each_device_masked(self, db: AsyncDatabaseManager) -> None:
        """Delivered, disowned and unreachable devices, and no token anywhere."""
        (user_id,) = await add_users(db, None)
        await _register(db, user_id, ANDROID_TOKEN, "android-gone-token", IOS_TOKEN)
        transport = FakePushDispatcher(platforms={"android"})
        transport.fail_next(PushDeviceGoneError("gone", status_code=404))

        async with db.get_session_context() as session:
            service = DeviceService(
                BaseRepository(session, model=NoticeDevice),
                [transport],
                delivery_log=NotificationDeliveryLog(db, Delivery),
            )
            result = await service.notify_user(
                user_id,
                PushPayloadSchema(title="Oi"),
                kind="campaign",
                source={"campaign": 7},
            )

        rows = await _log_rows(db)
        assert sorted(row.outcome for row in rows) == ["delivered", "pruned", "skipped"]
        by_outcome = {row.outcome: row for row in rows}
        assert by_outcome["pruned"].status_code == 404
        assert by_outcome["delivered"].message_id is not None
        assert by_outcome["skipped"].error_code == "NO_TRANSPORT"
        assert {(r.kind, r.channel, r.source["campaign"]) for r in rows} == {
            ("campaign", "push", 7)
        }
        assert result.delivered == 1
        dump = repr([dict(row.__dict__) for row in rows])
        assert ANDROID_TOKEN not in dump
        assert IOS_TOKEN not in dump
        assert not any("token" in column.name for column in Delivery.__table__.c)

    async def test_no_device_is_worth_a_row(self, db: AsyncDatabaseManager) -> None:
        """The most common answer to "why did it not arrive?"."""
        (user_id,) = await add_users(db, None)
        async with db.get_session_context() as session:
            service = DeviceService(
                BaseRepository(session, model=NoticeDevice),
                [FakePushDispatcher()],
                delivery_log=NotificationDeliveryLog(db, Delivery),
            )
            await service.notify_user(user_id, PushPayloadSchema(title="Oi"))
            await service.notify_user(
                user_id, PushPayloadSchema(title="Oi"), log_deliveries=False
            )

        (row,) = await _log_rows(db)
        assert (row.outcome, row.error_code) == ("skipped", "NO_DEVICE")

    async def test_a_broken_log_does_not_stop_the_push(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The table is gone: the push goes out and the error is logged."""
        (user_id,) = await add_users(db, None)
        await _register(db, user_id, ANDROID_TOKEN)
        async with db.engine.begin() as connection:
            await connection.run_sync(Delivery.__table__.drop)
        transport = FakePushDispatcher()

        async with db.get_session_context() as session:
            service = DeviceService(
                BaseRepository(session, model=NoticeDevice),
                [transport],
                delivery_log=NotificationDeliveryLog(db, Delivery),
            )
            with caplog.at_level(logging.ERROR):
                result = await service.notify_user(
                    user_id, PushPayloadSchema(title="Oi")
                )
            assert len(await service.list_for_user(user_id)) == 1

        assert result.delivered == 1
        assert len(transport.sent) == 1
        assert "were not written" in caplog.text
        assert ANDROID_TOKEN not in caplog.text

    async def test_a_custom_log_that_raises_is_contained(
        self, db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A project's own log gets the same guarantee."""

        class Broken:
            """A log that always fails."""

            async def record_push(self, *args: Any, **kwargs: Any) -> None:
                """Fail.

                Args:
                    *args (Any): Ignored.
                    **kwargs (Any): Ignored.

                Raises:
                    RuntimeError: Always.
                """
                raise RuntimeError("log is down")

        (user_id,) = await add_users(db, None)
        await _register(db, user_id, ANDROID_TOKEN)
        async with db.get_session_context() as session:
            service = DeviceService(
                BaseRepository(session, model=NoticeDevice),
                [FakePushDispatcher()],
                delivery_log=Broken(),
            )
            result = await service.notify_user(user_id, PushPayloadSchema(title="Oi"))

        assert result.delivered == 1
        assert "were not recorded" in caplog.text


class TestOwnTransaction:
    async def test_survives_the_callers_rollback(
        self, db: AsyncDatabaseManager
    ) -> None:
        """What was sent stays recorded when the request that sent it fails."""
        (user_id,) = await add_users(db, None)
        log = NotificationDeliveryLog(db, Delivery)

        with pytest.raises(RuntimeError, match="request failed"):
            async with db.get_session_context() as session:
                await session.execute(select(func.count()).select_from(Delivery))
                await log.record(
                    user_id,
                    "push",
                    [DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)],
                )
                raise RuntimeError("request failed")

        assert len(await _log_rows(db)) == 1


class TestSkippedInBatch:
    async def test_a_reason_of_the_projects_own_enum_is_its_value(
        self, db: AsyncDatabaseManager
    ) -> None:
        """``str()`` of a ``(str, Enum)`` member is ``Class.MEMBER``."""

        class _Reason(str, Enum):  # noqa: UP042
            """How a service of ours declares its reasons."""

            QUIET = "QUIET_HOURS"

        (user_id,) = await add_users(db, None)
        await NotificationDeliveryLog(db, Delivery).record_skipped(
            [user_id], channel="push", reason=_Reason.QUIET
        )

        async with db.get_session_context() as session:
            assert await session.scalar(select(Delivery.error_code)) == "QUIET_HOURS"

    async def test_one_insert_for_the_whole_campaign(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Three opted-out recipients cost one statement."""
        users = await add_users(db, None, None, None)
        statements: list[str] = []

        def _keep(_c: Any, _cur: Any, statement: str, *_rest: Any) -> None:
            if statement.lstrip().upper().startswith("INSERT"):
                statements.append(statement)

        event.listen(db.engine.sync_engine, "before_cursor_execute", _keep)
        await NotificationDeliveryLog(db, Delivery).record_skipped(
            users,
            channel="push",
            reason=DeliverySkipReasonEnum.OPTED_OUT,
            kind="campaign",
            source={"campaign": 7},
        )
        await NotificationDeliveryLog(db, Delivery).record_skipped(
            [], channel="push", reason="QUIET_HOURS"
        )

        assert len(statements) == 1
        rows = await _log_rows(db)
        assert {row.user_id for row in rows} == set(users)
        assert {(row.outcome, row.error_code) for row in rows} == {
            ("skipped", "OPTED_OUT")
        }

    async def test_batches_above_the_limit(
        self, db: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A long list is split, and nothing is lost at the seam."""
        users = await add_users(db, *[None] * 5)
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.delivery_log.INSERT_BATCH_SIZE", 2
        )

        await NotificationDeliveryLog(db, Delivery).record_skipped(
            users, channel="push", reason="QUIET_HOURS"
        )

        assert {row.user_id for row in await _log_rows(db)} == set(users)


class TestReports:
    async def test_history_totals_and_reasons(self, db: AsyncDatabaseManager) -> None:
        """One user's history, and the period's totals and reasons."""
        first, second = await add_users(db, None, None)
        log = NotificationDeliveryLog(db, Delivery)
        delivered = DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)
        refused = DeliveryResult(
            outcome=DeliveryOutcomeEnum.FAILED, error_code="NETWORK_ERROR"
        )
        for user_id, results in ((first, [delivered, refused]), (second, [refused])):
            await log.record(user_id, "push", results, kind="order")
        await log.record(first, "email", [delivered], kind="order")

        page = await log.page(first, page_size=2)
        assert (page["total"], page["pages"], len(page["items"])) == (3, 2, 2)
        assert (await log.page(first, channel="email"))["total"] == 1

        totals = await log.totals()
        assert [(t.channel, t.outcome, t.count) for t in totals] == [
            ("push", "failed", 2),
            ("email", "delivered", 1),
            ("push", "delivered", 1),
        ]
        (reason,) = await log.failure_reasons(channel="push")
        assert (reason.error_code, reason.count) == ("NETWORK_ERROR", 2)
        tomorrow = utcnow() + timedelta(days=1)
        assert await log.totals(since=tomorrow) == []
        assert await log.failure_reasons(until=tomorrow - timedelta(days=2)) == []

    async def test_a_long_provider_answer_is_cut_to_the_column(
        self, db: AsyncDatabaseManager
    ) -> None:
        """PostgreSQL refuses an oversized value; the record must not vanish."""
        (user_id,) = await add_users(db, None)
        await NotificationDeliveryLog(db, Delivery).record(
            user_id,
            "push",
            [
                DeliveryResult(
                    outcome=DeliveryOutcomeEnum.FAILED,
                    error_code="E" * 300,
                    message_id="m" * 900,
                )
            ],
        )

        (row,) = await _log_rows(db)
        assert (len(row.error_code), len(row.message_id)) == (64, 255)

    async def test_the_existing_retention_purges_it(
        self, db: AsyncDatabaseManager
    ) -> None:
        """No purge of its own: ``purge_older_than`` covers the table."""
        (user_id,) = await add_users(db, None)
        await NotificationDeliveryLog(db, Delivery).record_skipped(
            [user_id], channel="push", reason="OLD"
        )
        async with db.get_session_context() as session:
            (row,) = await session.scalars(select(Delivery))
            row.created_at = utcnow() - timedelta(days=91)

        assert await purge_older_than(db, Delivery, "created_at", days=90) == 1


class TestPushChannel:
    async def test_payload_and_a_single_record(self, db: AsyncDatabaseManager) -> None:
        """The click target is never empty, and nobody logs twice."""
        (user_id,) = await add_users(db, None)
        await _register(db, user_id, ANDROID_TOKEN)
        transport = FakePushDispatcher()
        log = NotificationDeliveryLog(db, Delivery)
        channel = PushNotificationChannel(
            db,
            lambda session: DeviceService(
                BaseRepository(session, model=NoticeDevice),
                [transport],
                delivery_log=log,
            ),
        )
        notifier = UserNotifier(
            NotificationProcessor(
                db=db, model=Notice, channels=[channel], delivery_log=log
            )
        )

        sent = await notifier.notify(user_id, "Oi", "Tudo", kind="order")
        await notifier.notify(user_id, "Oi", "Tudo", url="/orders/9")
        await notifier.drain()

        payloads = [item.payload for item in transport.sent]
        assert {p.data["url"] for p in payloads} == {"/", "/orders/9"}
        assert str(sent) in {p.data["notification_id"] for p in payloads}
        assert len(await _log_rows(db)) == 2


def test_the_log_can_stand_without_an_inbox() -> None:
    """``notification_id`` is a foreign key only when the inbox is named."""
    assert Delivery.__table__.c.notification_id.foreign_keys
    assert not IntDelivery.__table__.c.notification_id.foreign_keys
    assert inspect(Delivery).columns["user_id"].nullable is False
