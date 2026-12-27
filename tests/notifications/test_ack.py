"""The client says it received the notification, through a signed URL (#1292)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.api.middlewares import AccessLogMiddleware
from tempest_fastapi_sdk.core import credential_query_keys
from tempest_fastapi_sdk.db import make_device_token_model
from tempest_fastapi_sdk.notifications import (
    BaseNotificationDeliveryModel,
    DeliveryOutcomeEnum,
    DeliveryReceiptResponseSchema,
    DeliveryResponseSchema,
    DeliveryResult,
    NotificationAckSigner,
    NotificationDeliveryLog,
    NotificationInbox,
    NotificationMessage,
    NotificationProcessor,
    NotificationReceiptMixin,
    PushNotificationChannel,
    SSENotificationChannel,
    UserNotifier,
    make_notification_delivery_model,
    make_notifications_router,
)
from tempest_fastapi_sdk.push import DeviceRegistrationSchema, DeviceService
from tempest_fastapi_sdk.sse import SSEBroker
from tempest_fastapi_sdk.testing.fakes import FakePushDispatcher
from tests.notifications._app import TABLES, Delivery, Notice, add_users

AckDelivery = make_notification_delivery_model(
    user_table="notice_users",
    notification_table="notices",
    tablename="ack_notice_deliveries",
    class_name="AckDelivery",
    track_receipts=True,
)
AckDevice = make_device_token_model(
    user_table="notice_users", tablename="ack_notice_devices", class_name="AckDevice"
)


class WrittenAckDelivery(NotificationReceiptMixin, BaseNotificationDeliveryModel):
    """A delivery table the project declares itself."""

    __tablename__ = "written_ack_deliveries"


TABLES.extend([AckDelivery.__table__, AckDevice.__table__])

SECRET: str = "an-application-secret-with-32-chars!"
DELIVERED: DeliveryResult = DeliveryResult(outcome=DeliveryOutcomeEnum.DELIVERED)
FAILED: DeliveryResult = DeliveryResult(outcome=DeliveryOutcomeEnum.FAILED)


class _CountingLog(NotificationDeliveryLog):
    """A log that counts how often the route reached it.

    Attributes:
        calls (int): Calls to :meth:`mark_received`.
    """

    calls: int = 0

    async def mark_received(self, notification_id: UUID, channel: str) -> bool:
        """Count the call and go on.

        Args:
            notification_id (UUID): The notification.
            channel (str): The channel.

        Returns:
            bool: Whether there was a delivery.
        """
        self.calls += 1
        return await super().mark_received(notification_id, channel)


def _refuse(why: str) -> None:
    """Fail the test from inside a dependency that must not run.

    Args:
        why (str): What went wrong.

    Raises:
        AssertionError: Always.
    """
    raise AssertionError(why)


def _app(
    db: AsyncDatabaseManager, signer: NotificationAckSigner, log: Any = None
) -> FastAPI:
    """Build an app whose every other route refuses the caller.

    Args:
        db (AsyncDatabaseManager): The database.
        signer (NotificationAckSigner): Signs the URLs.
        log (Any): The delivery log; the tracked table's by default.

    Returns:
        FastAPI: The app.
    """

    async def session() -> AsyncIterator[AsyncSession]:
        _refuse("the acknowledgement opened a request session")
        yield AsyncSession()

    def current_user_id() -> UUID:
        raise AssertionError("the acknowledgement asked who is calling")

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_notifications_router(
            inbox_factory=lambda s: NotificationInbox(BaseRepository(s, model=Notice)),
            session_factory=session,
            current_user_id=current_user_id,
            ack_signer=signer,
            delivery_log=log or NotificationDeliveryLog(db, AckDelivery),
        )
    )
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    """Open a client of an app.

    Args:
        app (FastAPI): The app.

    Returns:
        httpx.AsyncClient: The client.
    """
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )


async def _deliver(
    db: AsyncDatabaseManager, channel: str, *results: DeliveryResult
) -> UUID:
    """Store a notification and what one channel did with it.

    Args:
        db (AsyncDatabaseManager): The database.
        channel (str): The channel.
        *results (DeliveryResult): One per device.

    Returns:
        UUID: The notification.
    """
    (user_id,) = await add_users(db, None)
    async with db.get_session_context() as session:
        notice = Notice(user_id=user_id, kind="order", title="t", message="m")
        session.add(notice)
        await session.flush()
        notification_id: UUID = notice.id
    await NotificationDeliveryLog(db, AckDelivery).record(
        user_id, channel, results, notification_id=notification_id
    )
    return notification_id


async def _received(db: AsyncDatabaseManager) -> list[tuple[str, str, Any]]:
    """Read channel, outcome and receipt of every delivery.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        list[tuple[str, str, Any]]: One per row.
    """
    async with db.get_session_context() as session:
        rows: list[Any] = list(await session.scalars(select(AckDelivery)))
        return [(row.channel, row.outcome, row.received_at) for row in rows]


def _message(**overrides: Any) -> NotificationMessage:
    """Build a message for a random user.

    Args:
        **overrides (Any): Fields to replace.

    Returns:
        NotificationMessage: The message.
    """
    fields: dict[str, Any] = {
        "id": uuid4(),
        "user_id": uuid4(),
        "kind": "order",
        "title": "Pedido enviado",
        "message": "Saiu para entrega.",
    }
    return NotificationMessage(**(fields | overrides))


async def _sse_payload(
    message: NotificationMessage, signer: NotificationAckSigner | None
) -> dict[str, Any]:
    """Publish one message and read what the tab gets.

    Args:
        message (NotificationMessage): The message.
        signer (NotificationAckSigner | None): The channel's signer.

    Returns:
        dict[str, Any]: The event's JSON.
    """
    broker = SSEBroker()
    stream = broker.register(str(message.user_id))
    await SSENotificationChannel(broker, ack_signer=signer).deliver(message)
    chunk = await asyncio.wait_for(anext(stream.stream()), 2)
    text = chunk.decode() if isinstance(chunk, bytes) else str(chunk)
    (line,) = [line for line in text.splitlines() if line.startswith("data: ")]
    payload: dict[str, Any] = json.loads(line.removeprefix("data: "))
    return payload


class TestAck:
    async def test_marks_the_delivery_and_keeps_the_first_time(
        self, db: AsyncDatabaseManager
    ) -> None:
        """``204`` twice, and the second call does not move the timestamp."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, "sse", DELIVERED)
        url = signer.url(notification_id, "sse")

        async with _client(_app(db, signer)) as client:
            first = await client.post(url)
            ((_, _, stamped),) = await _received(db)
            second = await client.post(url)

        assert (first.status_code, first.content) == (204, b"")
        assert second.status_code == 204
        assert stamped is not None
        assert await _received(db) == [("sse", "delivered", stamped)]

    async def test_concurrent_calls_agree_on_one_time(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Every device answers at once; all rows end with one timestamp."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, "push", DELIVERED, DELIVERED, DELIVERED)
        url = signer.url(notification_id, "push")

        async with _client(_app(db, signer)) as client:
            answers = await asyncio.gather(*(client.post(url) for _ in range(12)))
            stamps = {stamp for _, _, stamp in await _received(db)}
            await client.post(url)

        assert {answer.status_code for answer in answers} == {204}
        assert len(stamps) == 1
        assert None not in stamps
        assert {stamp for _, _, stamp in await _received(db)} == stamps

    async def test_a_device_that_failed_is_not_received(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The URL names the channel, so only what was delivered is marked."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, "push", DELIVERED, FAILED)
        async with _client(_app(db, signer)) as client:
            answer = await client.post(signer.url(notification_id, "push"))
        assert answer.status_code == 204
        assert {
            outcome: stamp is not None for _, outcome, stamp in await _received(db)
        } == {"delivered": True, "failed": False}

    async def test_unknown_delivery_is_a_404(self, db: AsyncDatabaseManager) -> None:
        """No row, another channel's row and a failed row answer the same."""
        signer = NotificationAckSigner(SECRET)
        delivered = await _deliver(db, "sse", DELIVERED)
        async with _client(_app(db, signer)) as client:
            for url in (signer.url(uuid4(), "sse"), signer.url(delivered, "push")):
                answer = await client.post(url)
                assert answer.status_code == 404
                assert answer.json()["code"] == "NOTIFICATION_DELIVERY_NOT_FOUND"
        assert await _received(db) == [("sse", "delivered", None)]

    async def test_only_failed_attempts_is_a_404(
        self, db: AsyncDatabaseManager
    ) -> None:
        """There is no delivery to confirm."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, "push", FAILED)
        async with _client(_app(db, signer)) as client:
            answer = await client.post(signer.url(notification_id, "push"))
        assert answer.status_code == 404

    async def test_before_the_row_is_a_404_and_after_it_a_204(
        self, db: AsyncDatabaseManager
    ) -> None:
        """An acknowledgement that beats the record can be sent again."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, "email", DELIVERED)
        url = signer.url(notification_id, "sse")
        log = NotificationDeliveryLog(db, AckDelivery)
        async with db.get_session_context() as session:
            owner = await session.scalar(select(Notice.user_id))
        assert owner is not None
        async with _client(_app(db, signer)) as client:
            early = await client.post(url)
            await log.record(owner, "sse", [DELIVERED], notification_id=notification_id)
            late = await client.post(url)
        assert (early.status_code, late.status_code) == (404, 204)

    @pytest.mark.parametrize("channel", ["áudio ao vivo", "a/b", "50%?&#"])
    async def test_a_custom_channel_name_survives_the_url(
        self, db: AsyncDatabaseManager, channel: str
    ) -> None:
        """A project's own channel may have any name."""
        signer = NotificationAckSigner(SECRET)
        notification_id = await _deliver(db, channel, DELIVERED)
        async with _client(_app(db, signer)) as client:
            answer = await client.post(signer.url(notification_id, channel))
        assert answer.status_code == 204


class TestRefused:
    async def _refuses(self, db: AsyncDatabaseManager, *urls: str) -> None:
        """Assert each URL is a ``403`` that never reached the database.

        Args:
            db (AsyncDatabaseManager): The database.
            *urls (str): The URLs.
        """
        log = _CountingLog(db, AckDelivery)
        async with _client(_app(db, NotificationAckSigner(SECRET), log)) as client:
            for url in urls:
                answer = await client.post(url)
                assert answer.status_code == 403, url
                assert answer.json()["code"] == "NOTIFICATION_ACK_INVALID"
        assert log.calls == 0

    async def test_altered(self, db: AsyncDatabaseManager) -> None:
        """Another notification, channel, expiry, secret or signature."""
        notification_id = await _deliver(db, "sse", DELIVERED)
        url = NotificationAckSigner(SECRET).url(notification_id, "sse")
        path, query = url.split("?")
        sent = {key: values[0] for key, values in parse_qs(query).items()}
        flipped = ("A" if sent["sig"][0] != "A" else "B") + sent["sig"][1:]
        await self._refuses(
            db,
            url.replace("/sse/", "/push/"),
            url.replace(str(notification_id), str(uuid4())),
            url.replace(str(notification_id), notification_id.hex),
            url.replace(str(notification_id), "not-a-uuid"),
            f"{path}?{urlencode({**sent, 'exp': int(sent['exp']) + 1})}",
            f"{path}?{urlencode({**sent, 'sig': flipped})}",
            f"{path}?{urlencode({**sent, 'sig': sent['sig'][:-1]})}",
            NotificationAckSigner("another secret").url(notification_id, "sse"),
        )

    @pytest.mark.parametrize(
        "query",
        [
            "",
            "exp=1",
            "sig=x",
            "exp=&sig=",
            "exp=abc&sig=x",
            "exp=-1&sig=x",
            "exp=1e309&sig=x",
            pytest.param(f"exp={'9' * 5000}&sig=x", id="huge-exp"),
            "exp=%D9%A3&sig=x",
            "exp=1&sig=%C3%A7%C3%A3o",
            "exp=1&sig=%FF%FE",
            "exp=1&sig=%00",
        ],
    )
    async def test_malformed(self, db: AsyncDatabaseManager, query: str) -> None:
        """Nothing the caller writes becomes a ``422`` or a ``500``."""
        for path in (f"{uuid4()}/deliveries/sse", "%FF/deliveries/%00"):
            await self._refuses(db, f"/api/notifications/{path}/ack?{query}")

    async def test_expired(
        self, db: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Valid until the instant in ``exp``, refused from it on."""
        signer = NotificationAckSigner(SECRET, ttl=timedelta(minutes=5))
        notification_id = uuid4()
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.ack.time.time", lambda: 1_000.0
        )
        url = signer.url(notification_id, "sse")
        parts = parse_qs(urlsplit(url).query)
        assert parts["exp"] == ["1300"]
        proof = (str(notification_id), "sse", parts["exp"][0], parts["sig"][0])
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.ack.time.time", lambda: 1_299.9
        )
        assert signer.verify(*proof)
        monkeypatch.setattr(
            "tempest_fastapi_sdk.notifications.ack.time.time", lambda: 1_300.0
        )
        assert not signer.verify(*proof)
        await self._refuses(db, url)


class TestSigner:
    def test_the_key_is_not_the_secret(self) -> None:
        """Nothing readable on the signer gives the application secret away."""
        signer = NotificationAckSigner(SECRET)
        assert SECRET not in repr(signer)
        assert SECRET.encode() not in vars(signer).values()

    def test_a_lone_surrogate_is_refused_without_raising(self) -> None:
        """A server that decodes the path loosely does not break the check."""
        assert not NotificationAckSigner(SECRET).verify("\ud800", "\ud800", "1", "é")

    @pytest.mark.parametrize(
        "options",
        [
            {"secret": ""},
            {"secret": b"  "},
            {"ttl": timedelta(milliseconds=999)},
            {"field": ""},
            {"field": "url"},
            {"field": "kind"},
            {"field": "notification_id"},
        ],
    )
    def test_a_configuration_that_cannot_work_is_refused(
        self, options: dict[str, Any]
    ) -> None:
        """Including a field the push payload already uses."""
        with pytest.raises(ValueError):
            NotificationAckSigner(**({"secret": SECRET} | options))


class TestChannels:
    async def test_the_stream_carries_the_url(self) -> None:
        """Inside ``data``, under the configured name, for this channel."""
        message = _message(data={"order_id": "1"})
        signer = NotificationAckSigner(
            SECRET, url_prefix="https://api.test/v1/notifications/", field="confirm"
        )
        data = (await _sse_payload(message, signer))["data"]
        assert set(data) == {"order_id", "confirm"}
        assert data["confirm"].startswith(
            f"https://api.test/v1/notifications/{message.id}/deliveries/sse/ack?exp="
        )
        assert message.data == {"order_id": "1"}

    async def test_a_signal_has_nothing_to_confirm(self) -> None:
        """Its record has no notification id, so no URL could find it."""
        signal = _message(title=None, message=None, event="cart.changed")
        payload = await _sse_payload(signal, NotificationAckSigner(SECRET))
        assert payload["data"] == {}

    async def test_without_a_signer_the_stream_is_the_same(self) -> None:
        """The event keeps the exact fields it had."""
        message = _message(data={"order_id": "1"})
        assert await _sse_payload(message, None) == {
            "id": str(message.id),
            "kind": "order",
            "event": None,
            "title": "Pedido enviado",
            "message": "Saiu para entrega.",
            "url": None,
            "data": {"order_id": "1"},
            "created_at": message.created_at.isoformat(),
        }

    async def test_from_notify_to_the_receipt(self, db: AsyncDatabaseManager) -> None:
        """Push and stream each confirm their own delivery, inbox untouched."""
        (user_id,) = await add_users(db, None)
        async with db.get_session_context() as session:
            devices = DeviceService(BaseRepository(session, model=AckDevice), [])
            for token in ("android-one-0123456789", "android-two-0123456789"):
                await devices.register(
                    user_id, DeviceRegistrationSchema(platform="android", token=token)
                )
        signer = NotificationAckSigner(SECRET)
        log = NotificationDeliveryLog(db, AckDelivery)
        transport, broker = FakePushDispatcher(), SSEBroker()
        stream = broker.register(str(user_id))
        push = PushNotificationChannel(
            db,
            lambda s: DeviceService(BaseRepository(s, model=AckDevice), [transport]),
            ack_signer=signer,
        )
        notifier = UserNotifier(
            NotificationProcessor(
                db=db,
                model=Notice,
                channels=[SSENotificationChannel(broker, ack_signer=signer), push],
                delivery_log=log,
            )
        )
        await notifier.notify(user_id, "Oi", "Tudo", data={"order_id": "1"})
        await notifier.drain()

        urls = {item.payload.data["ack_url"] for item in transport.sent}
        assert len(transport.sent) == 2
        (push_url,) = urls
        async with _client(_app(db, signer, log)) as client:
            assert (await client.post(push_url)).status_code == 204
        assert {
            (channel, stamp is not None) for channel, _, stamp in await _received(db)
        } == {("push", True), ("sse", False)}

        chunk = await asyncio.wait_for(anext(stream.stream()), 2)
        assert "/deliveries/sse/ack?exp=" in str(chunk)
        async with db.get_session_context() as session:
            assert await session.scalar(select(Notice.data)) == {"order_id": "1"}


class TestOptIn:
    def test_a_table_without_the_column_is_refused_by_name(
        self, db: AsyncDatabaseManager
    ) -> None:
        """At start-up, and the message says what to add."""
        signer = NotificationAckSigner(SECRET)
        log = NotificationDeliveryLog(db, Delivery)
        with pytest.raises(ValueError, match=r"Delivery.*NotificationReceiptMixin"):
            _app(db, signer, log)
        with pytest.raises(ValueError, match=r"Delivery.*NotificationReceiptMixin"):
            NotificationProcessor(
                db=db,
                model=Notice,
                channels=[SSENotificationChannel(SSEBroker(), ack_signer=signer)],
                delivery_log=log,
            )

    def test_a_signer_without_a_log_is_refused(self, db: AsyncDatabaseManager) -> None:
        """Every URL would answer ``404``."""
        with pytest.raises(ValueError, match="delivery_log"):
            NotificationProcessor(
                db=db,
                model=Notice,
                channels=[
                    SSENotificationChannel(
                        SSEBroker(), ack_signer=NotificationAckSigner(SECRET)
                    )
                ],
            )

    @pytest.mark.parametrize("given", ["ack_signer", "delivery_log"])
    def test_the_router_takes_both_or_neither(
        self, db: AsyncDatabaseManager, given: str
    ) -> None:
        """Half a configuration is a mistake, not a missing route."""
        options: dict[str, Any] = {
            "ack_signer": NotificationAckSigner(SECRET),
            "delivery_log": NotificationDeliveryLog(db, AckDelivery),
        }
        with pytest.raises(ValueError, match="ack_signer and delivery_log"):
            make_notifications_router(
                inbox_factory=lambda s: NotificationInbox(
                    BaseRepository(s, model=Notice)
                ),
                session_factory=lambda: iter(()),  # type: ignore[arg-type,return-value]
                current_user_id=lambda: None,
                **{given: options[given]},
            )

    def test_the_default_table_and_router_are_the_same(self) -> None:
        """No column, no route and no hidden parameter without a signer."""

        async def session() -> AsyncIterator[AsyncSession]:
            _refuse("nothing here opens a session")
            yield AsyncSession()

        router = make_notifications_router(
            inbox_factory=lambda s: NotificationInbox(BaseRepository(s, model=Notice)),
            session_factory=session,
            current_user_id=lambda: None,
        )
        app = FastAPI()
        app.include_router(router)
        assert not [path for path in app.openapi()["paths"] if "deliveries" in path]
        assert "sig" not in credential_query_keys()
        assert "received_at" not in Delivery.__table__.c
        assert "received_at" not in DeliveryResponseSchema.model_fields

    async def test_the_history_shows_the_receipt_only_when_tracked(
        self, db: AsyncDatabaseManager
    ) -> None:
        """A table without the column keeps the line it always had."""
        notification_id = await _deliver(db, "sse", DELIVERED)
        tracked = NotificationDeliveryLog(db, AckDelivery)
        await tracked.mark_received(notification_id, "sse")
        async with db.get_session_context() as session:
            owner = await session.scalar(select(Notice.user_id))
        assert owner is not None
        (line,) = (await tracked.page(owner))["items"]
        assert isinstance(line, DeliveryReceiptResponseSchema)
        assert line.received_at is not None

        plain = NotificationDeliveryLog(db, Delivery)
        await plain.record(owner, "sse", [DELIVERED])
        (old,) = (await plain.page(owner))["items"]
        assert "received_at" not in old.model_dump()

    def test_the_mixin_goes_on_a_written_model(self, db: AsyncDatabaseManager) -> None:
        """A project that declares its table adds the mixin to it."""
        assert WrittenAckDelivery.__table__.c.received_at.nullable
        assert NotificationDeliveryLog(db, WrittenAckDelivery).tracks_receipts
        assert not NotificationDeliveryLog(db, Delivery).tracks_receipts


async def test_the_signature_stays_out_of_the_access_log(
    db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
) -> None:
    """The line says the route was called and not with what."""
    signer = NotificationAckSigner(SECRET)
    app = _app(db, signer)
    app.add_middleware(AccessLogMiddleware)
    url = signer.url(await _deliver(db, "sse", DELIVERED), "sse")
    signature = parse_qs(urlsplit(url).query)["sig"][0]
    with caplog.at_level(logging.INFO):
        async with _client(app) as client:
            await client.post(url)
    dump = " ".join(
        str(vars(record))
        for record in caplog.records
        if record.name == "tempest.access"
    )
    assert "sig=[REDACTED]" in dump
    assert signature not in dump


class TestDeliveryLogProvider:
    """The ack route resolves ``delivery_log`` through FastAPI's DI graph."""

    async def test_override_swaps_the_database_the_ack_route_writes_to(
        self, db: AsyncDatabaseManager, tmp_path: Path
    ) -> None:
        """``app.dependency_overrides[provider]`` redirects writes."""
        other_db = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'other.db'}")
        await other_db.connect()
        await other_db.create_tables()
        try:
            notification_id = await _deliver(other_db, "sse", DELIVERED)
            signer = NotificationAckSigner(SECRET)
            url = signer.url(notification_id, "sse")

            def get_log() -> NotificationDeliveryLog:
                return NotificationDeliveryLog(db, AckDelivery)

            async def session() -> AsyncIterator[AsyncSession]:
                _refuse("the acknowledgement opened a request session")
                yield AsyncSession()

            app = FastAPI()
            register_exception_handlers(app)
            app.include_router(
                make_notifications_router(
                    inbox_factory=lambda s: NotificationInbox(
                        BaseRepository(s, model=Notice)
                    ),
                    session_factory=session,
                    current_user_id=lambda: None,
                    ack_signer=signer,
                    delivery_log=get_log,
                )
            )
            app.dependency_overrides[get_log] = lambda: NotificationDeliveryLog(
                other_db, AckDelivery
            )

            async with _client(app) as client:
                response = await client.post(url)

            assert response.status_code == 204
            rows = await _received(other_db)
            assert len(rows) == 1
            assert rows[0][2] is not None
            assert await _received(db) == []
        finally:
            await other_db.drop_tables()
            await other_db.disconnect()

    async def test_async_provider_is_supported(self, db: AsyncDatabaseManager) -> None:
        """An async dependency provider works without wrapping."""
        notification_id = await _deliver(db, "sse", DELIVERED)
        signer = NotificationAckSigner(SECRET)
        url = signer.url(notification_id, "sse")

        async def get_log() -> NotificationDeliveryLog:
            return NotificationDeliveryLog(db, AckDelivery)

        async def session() -> AsyncIterator[AsyncSession]:
            _refuse("the acknowledgement opened a request session")
            yield AsyncSession()

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_notifications_router(
                inbox_factory=lambda s: NotificationInbox(
                    BaseRepository(s, model=Notice)
                ),
                session_factory=session,
                current_user_id=lambda: None,
                ack_signer=signer,
                delivery_log=get_log,
            )
        )

        async with _client(app) as client:
            response = await client.post(url)

        assert response.status_code == 204
        assert (await _received(db))[0][2] is not None

    async def test_provider_returning_untracked_table_raises_on_first_hit(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Validation runs on resolution when a callable provider is given."""
        signer = NotificationAckSigner(SECRET)

        def get_log() -> NotificationDeliveryLog:
            return NotificationDeliveryLog(db, Delivery)

        async def session() -> AsyncIterator[AsyncSession]:
            _refuse("the acknowledgement opened a request session")
            yield AsyncSession()

        app = FastAPI()
        app.include_router(
            make_notifications_router(
                inbox_factory=lambda s: NotificationInbox(
                    BaseRepository(s, model=Notice)
                ),
                session_factory=session,
                current_user_id=lambda: None,
                ack_signer=signer,
                delivery_log=get_log,
            )
        )

        with pytest.raises(ValueError, match=r"Delivery.*NotificationReceiptMixin"):
            async with _client(app) as client:
                await client.post(signer.url(UUID(int=1), "sse"))
