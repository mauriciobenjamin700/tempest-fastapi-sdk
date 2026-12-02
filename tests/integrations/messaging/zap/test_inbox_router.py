"""Tests for ``make_zap_inbox_router``: claim, track, and background reply sessions."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import APIRouter, FastAPI, Request
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
    AcceptedResponseStatus,
    ZapClient,
    ZapDeliveryMixin,
    ZapInboundMediaTypeEnum,
    ZapInboundMessage,
    ZapInboundMessageMixin,
    ZapInboundOutcomeEnum,
    ZapInbox,
    ZapJidServerEnum,
    ZapStatusCallback,
    is_replyable,
    make_zap_inbox_router,
    make_zap_webhook_dependency,
    webhook_verifier,
)
from tempest_fastapi_sdk.testing.fakes import (
    FakeZapClient,
    make_zap_inbound,
    make_zap_status,
    sign_zap_webhook,
)

SECRET: str = "meu-segredo-inbox"
ROUTER_LOGGER: str = "tempest_fastapi_sdk.integrations.messaging.zap.router"


class InboxRouterMessageModel(ZapInboundMessageMixin, BaseModel):
    """Inbound message table used exclusively by ``test_inbox_router.py``."""

    __tablename__ = "test_zap_inbox_router_messages"


class InboxRouterDeliveryModel(ZapDeliveryMixin, BaseModel):
    """Outbound delivery table used exclusively by ``test_zap_inbox_router.py``."""

    __tablename__ = "test_zap_inbox_router_deliveries"


class SessionTracker:
    """Wrap an ``AsyncDatabaseManager`` session generator and record lifecycle events.

    Records every opened :class:`AsyncSession` along with whether its generator
    ``finally`` block has already run, allowing tests to prove that the HTTP
    request session closed before ``on_reply`` began and that the background
    session closed after ``on_reply`` finished.
    """

    def __init__(self, db: AsyncDatabaseManager) -> None:
        """Bind the tracker to a database manager.

        Args:
            db (AsyncDatabaseManager): Active database manager.
        """
        self.db: AsyncDatabaseManager = db
        self.sessions: list[AsyncSession] = []
        self.closed: list[bool] = []

    async def get_session(self) -> AsyncIterator[AsyncSession]:
        """Yield a managed session and record open/close transitions.

        Yields:
            AsyncSession: Fresh SQLAlchemy async session.
        """
        async for session in self.db.session_dependency():
            index: int = len(self.sessions)
            self.sessions.append(session)
            self.closed.append(False)
            try:
                yield session
            finally:
                self.closed[index] = True


def _serialize(
    payload: ZapInboundMessage | ZapStatusCallback | dict[str, Any] | bytes,
) -> bytes:
    """Encode a webhook payload to raw JSON bytes.

    Args:
        payload (ZapInboundMessage | ZapStatusCallback | dict[str, Any] | bytes):
            Model, mapping, or raw bytes.

    Returns:
        bytes: Wire bytes ready for signing.
    """
    if isinstance(payload, bytes):
        return payload
    if isinstance(payload, (ZapInboundMessage, ZapStatusCallback)):
        return payload.model_dump_json(by_alias=True).encode("utf-8")
    return json.dumps(payload).encode("utf-8")


async def _post_signed(
    app: FastAPI,
    payload: ZapInboundMessage | ZapStatusCallback | dict[str, Any] | bytes,
    *,
    path: str = "/webhooks/zap",
    secret: str = SECRET,
) -> httpx.Response:
    """POST a signed webhook delivery directly against ``app`` via ASGI.

    Args:
        app (FastAPI): Target application.
        payload (ZapInboundMessage | ZapStatusCallback | dict[str, Any] | bytes):
            Webhook body.
        path (str): Route path.
        secret (str): Secret used to compute the HMAC signature.

    Returns:
        httpx.Response: The ASGI response after background tasks finish.
    """
    body: bytes = _serialize(payload)
    transport: httpx.ASGITransport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        return await client.post(
            path,
            content=body,
            headers={ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(body, secret)},
        )


@pytest_asyncio.fixture
async def file_db(tmp_path: Path) -> AsyncIterator[AsyncDatabaseManager]:
    """Provide a file-backed SQLite database manager disposed on teardown.

    Args:
        tmp_path (Path): Per-test temporary directory.

    Yields:
        AsyncDatabaseManager: Connected manager with inbox tables created.
    """
    db_file: Path = tmp_path / "zap_inbox.db"
    db: AsyncDatabaseManager = AsyncDatabaseManager(f"sqlite+aiosqlite:///{db_file}")
    await db.connect()
    await db.create_tables()
    try:
        yield db
    finally:
        await db.disconnect()


class TestInboundClaimAndBackgroundReply:
    """``message.received`` claims on the request session and replies in background."""

    async def test_claims_and_replies_in_independent_background_session(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """``on_reply`` runs after the request session closes, on its own session."""
        tracker: SessionTracker = SessionTracker(file_db)
        fake_zap: FakeZapClient = FakeZapClient()
        observations: dict[str, Any] = {}

        async def on_reply(
            message: ZapInboundMessage,
            inbox: ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel],
        ) -> None:
            """Assert session isolation and send an idempotent reply.

            Args:
                message (ZapInboundMessage): Claimed inbound message.
                inbox (ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel]):
                    Background-scoped inbox.
            """
            assert len(tracker.sessions) == 2
            request_session: AsyncSession = tracker.sessions[0]
            bg_session: AsyncSession = tracker.sessions[1]
            observations["request_closed_before_reply"] = tracker.closed[0]
            observations["bg_closed_during_reply"] = tracker.closed[1]
            observations["same_session"] = bg_session is request_session
            observations["inbox_uses_bg_session"] = (
                inbox.deliveries.session is bg_session
            )
            assert message.chat_key is not None
            await inbox.send_reply(
                message.chat_key,
                message.message_id,
                f"Recebido: {message.text}",
            )

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=tracker.get_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
                on_reply=on_reply,
            )
        )

        response = await _post_signed(
            app, make_zap_inbound(message_id="MSG-BG-1", text="Oi!")
        )

        assert response.status_code == 200
        assert response.json() == {
            "status": "stored",
            "event": "message.received",
        }
        assert observations == {
            "request_closed_before_reply": True,
            "bg_closed_during_reply": False,
            "same_session": False,
            "inbox_uses_bg_session": True,
        }
        assert tracker.closed == [True, True]
        assert len(fake_zap.sent) == 1
        assert fake_zap.sent[0].idempotency_key == "reply_MSG-BG-1"
        assert fake_zap.sent[0].text == "Recebido: Oi!"

        async for verify_session in file_db.session_dependency():
            msg_row = await BaseRepository(
                verify_session, model=InboxRouterMessageModel
            ).get({"message_id": "MSG-BG-1"})
            delivery_row = await BaseRepository(
                verify_session, model=InboxRouterDeliveryModel
            ).get({"idempotency_key": "reply_MSG-BG-1"})
            assert msg_row.text == "Oi!"
            assert delivery_row.outbound_id == "out-1"
            assert delivery_row.status == "queued"

    async def test_default_predicate_skips_duplicate_group_lid_and_captionless(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Default ``is_replyable`` skips duplicates, groups, LIDs and bare media."""
        fake_zap: FakeZapClient = FakeZapClient()
        replied_ids: list[str] = []

        async def on_reply(
            message: ZapInboundMessage,
            inbox: ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel],
        ) -> None:
            """Record replied message ids and send a reply.

            Args:
                message (ZapInboundMessage): Claimed inbound message.
                inbox (ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel]):
                    Background inbox.
            """
            replied_ids.append(message.message_id)
            assert message.chat_key is not None
            await inbox.send_reply(message.chat_key, message.message_id, "ok")

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
                on_reply=on_reply,
            )
        )

        first = await _post_signed(app, make_zap_inbound(message_id="DUP-1", text="Oi"))
        duplicate = await _post_signed(
            app, make_zap_inbound(message_id="DUP-1", text="Oi")
        )
        group = await _post_signed(
            app,
            make_zap_inbound(
                message_id="GRP-1",
                from_="120363000000000000@g.us",
                chat_key=None,
                text="bom dia",
            ),
        )
        unmapped_lid = await _post_signed(
            app,
            make_zap_inbound(
                message_id="LID-1",
                from_="145848633667620@lid",
                chat_key=None,
                text="oi",
            ),
        )
        captionless_audio = await _post_signed(
            app,
            make_zap_inbound(
                message_id="AUD-1",
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
                media_url="/message/AUD-1/media",
            ),
        )

        assert first.json() == {"status": "stored", "event": "message.received"}
        assert duplicate.json() == {"status": "duplicate", "event": "message.received"}
        assert group.json() == {"status": "skipped", "event": "message.received"}
        assert unmapped_lid.json() == {"status": "stored", "event": "message.received"}
        assert captionless_audio.json() == {
            "status": "stored",
            "event": "message.received",
        }
        assert replied_ids == ["DUP-1"]
        assert len(fake_zap.sent) == 1

    async def test_custom_should_reply_allows_captionless_media(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Custom ``should_reply`` can opt into replying to media without caption."""
        fake_zap: FakeZapClient = FakeZapClient()

        def allow_captionless(
            outcome: ZapInboundOutcomeEnum, message: ZapInboundMessage
        ) -> bool:
            """Accept freshly stored messages even without caption text.

            Args:
                outcome (ZapInboundOutcomeEnum): Claim outcome.
                message (ZapInboundMessage): Validated message.

            Returns:
                bool: ``True`` when replyable without requiring text.
            """
            return is_replyable(outcome, message, require_text=False)

        async def on_reply(
            message: ZapInboundMessage,
            inbox: ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel],
        ) -> None:
            """Reply acknowledging received audio.

            Args:
                message (ZapInboundMessage): Claimed message.
                inbox (ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel]):
                    Background inbox.
            """
            assert message.chat_key is not None
            await inbox.send_reply(
                message.chat_key, message.message_id, "Áudio recebido!"
            )

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
                on_reply=on_reply,
                should_reply=allow_captionless,
            )
        )

        response = await _post_signed(
            app,
            make_zap_inbound(
                message_id="AUD-CUSTOM",
                text=None,
                media_type=ZapInboundMediaTypeEnum.AUDIO,
                media_url="/message/AUD-CUSTOM/media",
            ),
        )

        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}
        assert len(fake_zap.sent) == 1
        assert fake_zap.sent[0].idempotency_key == "reply_AUD-CUSTOM"

    async def test_exception_in_on_reply_is_logged_with_message_id_and_returns_200(
        self, file_db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An exception in ``on_reply`` neither fails the 200 nor leaks the session."""
        tracker: SessionTracker = SessionTracker(file_db)
        fake_zap: FakeZapClient = FakeZapClient()

        async def failing_reply(
            message: ZapInboundMessage,
            inbox: ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel],
        ) -> None:
            """Raise unconditionally to simulate a failing background reply.

            Args:
                message (ZapInboundMessage): Claimed message.
                inbox (ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel]):
                    Background inbox.

            Raises:
                RuntimeError: Always.
            """
            raise RuntimeError(f"gateway down for {message.message_id}")

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=tracker.get_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
                on_reply=failing_reply,
            )
        )

        with caplog.at_level(logging.ERROR, logger=ROUTER_LOGGER):
            response = await _post_signed(
                app, make_zap_inbound(message_id="ERR-42", text="Oi")
            )

        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}
        assert tracker.closed == [True, True]
        error_records = [rec for rec in caplog.records if rec.levelno == logging.ERROR]
        assert len(error_records) == 1
        assert "ERR-42" in error_records[0].getMessage()
        assert getattr(error_records[0], "message_id", None) == "ERR-42"
        assert error_records[0].exc_info is not None

    async def test_without_on_reply_claims_only(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Omitting ``on_reply`` stores the claim and opens only the request session."""
        tracker: SessionTracker = SessionTracker(file_db)
        fake_zap: FakeZapClient = FakeZapClient()

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=tracker.get_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
            )
        )

        response = await _post_signed(
            app, make_zap_inbound(message_id="CLAIM-ONLY", text="Oi")
        )

        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}
        assert len(tracker.sessions) == 1
        assert tracker.closed == [True]
        assert fake_zap.sent == []

    async def test_custom_accepted_servers_and_async_client_dependency(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Custom ``accepted_servers`` and async ``client_dependency`` both work."""
        fake_zap: FakeZapClient = FakeZapClient()

        async def get_client() -> ZapClient:
            """Return the fake client asynchronously.

            Returns:
                ZapClient: In-memory test double.
            """
            return fake_zap

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=get_client,
                secret=SECRET,
                accepted_servers=frozenset({ZapJidServerEnum.GROUP}),
            )
        )

        response = await _post_signed(
            app,
            make_zap_inbound(
                message_id="GRP-ACCEPTED",
                from_="120363000000000000@g.us",
                chat_key=None,
                text="aviso",
            ),
        )

        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}

    async def test_dependency_override_reaches_both_request_and_background_sessions(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Overriding ``session_factory`` in FastAPI reaches the background task too."""
        tracker: SessionTracker = SessionTracker(file_db)
        fake_zap: FakeZapClient = FakeZapClient()

        async def unused_session() -> AsyncIterator[AsyncSession]:
            """Fail if called when overridden.

            Yields:
                AsyncSession: Never reached.
            """
            raise AssertionError("original session_factory should not run")
            yield  # pragma: no cover

        async def on_reply(
            message: ZapInboundMessage,
            inbox: ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel],
        ) -> None:
            """Send a reply through the overridden session.

            Args:
                message (ZapInboundMessage): Claimed message.
                inbox (ZapInbox[InboxRouterMessageModel, InboxRouterDeliveryModel]):
                    Background inbox.
            """
            assert message.chat_key is not None
            await inbox.send_reply(message.chat_key, message.message_id, "override ok")

        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=unused_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
                on_reply=on_reply,
            )
        )
        app.dependency_overrides[unused_session] = tracker.get_session

        response = await _post_signed(
            app, make_zap_inbound(message_id="OVR-1", text="Oi")
        )

        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}
        assert len(tracker.sessions) == 2
        assert tracker.closed == [True, True]
        assert len(fake_zap.sent) == 1


class TestStatusAndUnknownEvents:
    """Status callbacks advance monotonically and unknown events answer ignored."""

    async def test_status_callback_advances_and_ignores_regression(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Forward transitions return ``applied`` and regressions return ``stale``."""
        fake_zap: FakeZapClient = FakeZapClient()
        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
            )
        )

        delivered = await _post_signed(
            app,
            make_zap_status(id="out-50", status=AcceptedResponseStatus.DELIVERED),
        )
        stale_sent = await _post_signed(
            app,
            make_zap_status(id="out-50", status=AcceptedResponseStatus.SENT),
        )
        read = await _post_signed(
            app,
            make_zap_status(id="out-50", status=AcceptedResponseStatus.READ),
        )
        stale_failed = await _post_signed(
            app,
            make_zap_status(
                id="out-50",
                status=AcceptedResponseStatus.FAILED,
                error="late failure",
            ),
        )

        assert delivered.json() == {
            "status": "applied",
            "event": "message.delivered",
        }
        assert stale_sent.json() == {
            "status": "stale",
            "event": "message.sent",
        }
        assert read.json() == {
            "status": "applied",
            "event": "message.read",
        }
        assert stale_failed.json() == {
            "status": "stale",
            "event": "message.failed",
        }

        async for verify_session in file_db.session_dependency():
            row = await BaseRepository(
                verify_session, model=InboxRouterDeliveryModel
            ).get({"outbound_id": "out-50"})
            assert row.status == "read"
            assert row.error is None

    async def test_unknown_event_returns_200_ignored_without_leaking_values(
        self, file_db: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Unmodeled events answer ``200`` with ``status='ignored'``."""
        fake_zap: FakeZapClient = FakeZapClient()
        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
            )
        )

        with caplog.at_level(logging.DEBUG, logger=ROUTER_LOGGER):
            response = await _post_signed(
                app,
                {
                    "event": "message.edited",
                    "messageId": "E-1",
                    "secretText": "privado",
                },
            )

        assert response.status_code == 200
        assert response.json() == {"status": "ignored", "event": "message.edited"}
        assert "message.edited" in caplog.text
        assert "secretText" in caplog.text
        assert "privado" not in caplog.text


class TestSecurityAndConstruction:
    """Signature enforcement, fail-closed construction, and OpenAPI defaults."""

    async def test_unsigned_or_wrong_signature_returns_401(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Missing or invalid signatures return ``401`` and persist nothing."""
        fake_zap: FakeZapClient = FakeZapClient()
        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                secret=SECRET,
            )
        )

        body: bytes = _serialize(make_zap_inbound(message_id="UNAUTH-1", text="Oi"))
        transport: httpx.ASGITransport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            missing = await client.post("/webhooks/zap", content=body)
            wrong = await client.post(
                "/webhooks/zap",
                content=body,
                headers={ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(body, "outro")},
            )

        assert missing.status_code == 401
        assert wrong.status_code == 401
        async for verify_session in file_db.session_dependency():
            count = await BaseRepository(
                verify_session, model=InboxRouterMessageModel
            ).count()
            assert count == 0

    @pytest.mark.parametrize(
        "extra_kwargs",
        [
            pytest.param({}, id="neither"),
            pytest.param({"secret": ""}, id="empty-str"),
            pytest.param({"secret": b""}, id="empty-bytes"),
            pytest.param(
                {
                    "secret": SECRET,
                    "verify": make_zap_webhook_dependency(secret=SECRET),
                },
                id="both",
            ),
        ],
    )
    def test_refuses_invalid_secret_or_verify_combinations(
        self, extra_kwargs: dict[str, Any]
    ) -> None:
        """Fail closed when verification is missing, empty, or duplicated."""

        async def dummy_session() -> AsyncIterator[AsyncSession]:
            yield  # type: ignore[misc]

        with pytest.raises(ValueError):
            make_zap_inbox_router(
                session_factory=dummy_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=FakeZapClient,
                **extra_kwargs,
            )

    @pytest.mark.parametrize(
        "bad_kwargs",
        [
            pytest.param({"session_factory": "not-callable"}, id="session_factory"),
            pytest.param({"client_dependency": 123}, id="client_dependency"),
            pytest.param({"on_reply": "not-callable"}, id="on_reply"),
            pytest.param({"should_reply": 42}, id="should_reply"),
        ],
    )
    def test_refuses_non_callable_hooks(self, bad_kwargs: dict[str, Any]) -> None:
        """Non-callable callbacks fail fast at router construction time."""

        async def dummy_session() -> AsyncIterator[AsyncSession]:
            yield  # type: ignore[misc]

        kwargs: dict[str, Any] = {
            "session_factory": dummy_session,
            "message_model": InboxRouterMessageModel,
            "delivery_model": InboxRouterDeliveryModel,
            "client_dependency": FakeZapClient,
            "secret": SECRET,
            **bad_kwargs,
        }
        with pytest.raises(TypeError):
            make_zap_inbox_router(**kwargs)

    def test_refuses_session_factory_with_required_parameter(self) -> None:
        """A ``get_session(request)`` is refused at construction, naming the param.

        The background task calls ``session_factory()`` with no arguments, so
        this factory would answer the request and then fail every reply.
        """

        async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
            yield  # type: ignore[misc]

        with pytest.raises(ValueError, match="requires 'request'"):
            make_zap_inbox_router(
                session_factory=get_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=FakeZapClient,
                secret=SECRET,
            )

    def test_accepts_session_factory_with_only_optional_parameters(self) -> None:
        """Defaults and ``*args``/``**kwargs`` do not count as required."""

        async def get_session(
            *args: object, echo: bool = False, **kwargs: object
        ) -> AsyncIterator[AsyncSession]:
            yield  # type: ignore[misc]

        router: APIRouter = make_zap_inbox_router(
            session_factory=get_session,
            message_model=InboxRouterMessageModel,
            delivery_model=InboxRouterDeliveryModel,
            client_dependency=FakeZapClient,
            secret=SECRET,
        )
        assert len(router.routes) == 1

    async def test_accepts_custom_verify_and_custom_path(
        self, file_db: AsyncDatabaseManager
    ) -> None:
        """Custom ``verify`` dependency and ``path`` work end-to-end."""
        fake_zap: FakeZapClient = FakeZapClient()
        app: FastAPI = FastAPI()
        app.include_router(
            make_zap_inbox_router(
                session_factory=file_db.session_dependency,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=lambda: fake_zap,
                verify=make_zap_webhook_dependency(
                    verifier=webhook_verifier("rotated-secret")
                ),
                path="/api/hooks/zap",
            )
        )

        response = await _post_signed(
            app,
            make_zap_inbound(message_id="ROT-1", text="Oi"),
            path="/api/hooks/zap",
            secret="rotated-secret",
        )
        assert response.status_code == 200
        assert response.json() == {"status": "stored", "event": "message.received"}

    def test_hidden_from_openapi_by_default_and_documented_when_enabled(self) -> None:
        """``include_in_schema`` defaults to ``False`` and supports ``docs_locale``."""

        async def dummy_session() -> AsyncIterator[AsyncSession]:
            yield  # type: ignore[misc]

        hidden_app: FastAPI = FastAPI()
        hidden_router: APIRouter = make_zap_inbox_router(
            session_factory=dummy_session,
            message_model=InboxRouterMessageModel,
            delivery_model=InboxRouterDeliveryModel,
            client_dependency=FakeZapClient,
            secret=SECRET,
        )
        hidden_app.include_router(hidden_router)
        assert "/webhooks/zap" not in hidden_app.openapi()["paths"]

        visible_app: FastAPI = FastAPI()
        visible_app.include_router(
            make_zap_inbox_router(
                session_factory=dummy_session,
                message_model=InboxRouterMessageModel,
                delivery_model=InboxRouterDeliveryModel,
                client_dependency=FakeZapClient,
                secret=SECRET,
                tags=["webhooks"],
                include_in_schema=True,
                docs_locale="pt-BR",
            )
        )
        schema: dict[str, Any] = visible_app.openapi()
        op: dict[str, Any] = schema["paths"]["/webhooks/zap"]["post"]
        assert op["tags"] == ["webhooks"]
        assert op["summary"] == "Receber um webhook do zap-api com ZapInbox"
        assert op["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": "#/components/schemas/ZapWebhookResponseSchema"
        }
