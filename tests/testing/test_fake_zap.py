"""Tests for ``FakeZapClient`` and the zap-api webhook test helpers."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk import testing as sdk_testing
from tempest_fastapi_sdk.exceptions import ZapSendFailedException
from tempest_fastapi_sdk.integrations.messaging.zap import (
    ZAP_WEBHOOK_SIGNATURE_HEADER,
    ZAP_WEBHOOK_SIGNATURE_PREFIX,
    AcceptedResponseStatus,
    SendTextRequest,
    ZapClient,
    ZapDeliveryMixin,
    ZapInboundMediaTypeEnum,
    ZapInboundMessage,
    ZapInboundMessageMixin,
    ZapInboundOutcomeEnum,
    ZapInbox,
    ZapJidServerEnum,
    ZapOutboundKindEnum,
    ZapStatusCallback,
    ZapStatusOutcomeEnum,
    ZapWebhookDelivery,
    ZapWebhookEventEnum,
    make_zap_webhook_dependency,
    webhook_verifier,
)
from tempest_fastapi_sdk.testing.fakes import (
    FakeZapClient,
    ZapSentText,
    make_zap_inbound,
    make_zap_status,
    sign_zap_webhook,
)

GATEWAY_SECRET: str = "meu-segredo"
GATEWAY_INBOUND_BODY: bytes = (
    '{"event":"message.received","messageId":"ABCD1234",'
    '"from":"5511999999999@s.whatsapp.net","chatKey":"5511999999999",'
    '"pushName":"Fulano","text":"Olá!","mediaType":null,"mediaUrl":null,'
    '"timestamp":"2026-04-21T18:30:00.000Z"}'
).encode()
GATEWAY_INBOUND_SIGNATURE: str = (
    "sha256=6728bcf881a4e6eeeb16e4987d235970d4c406ad8ee365e59e2ea7d68aff0f99"
)
GATEWAY_STATUS_BODY: bytes = (
    b'{"event":"message.delivered","id":"outbound-uuid","consumer":"billing-api",'
    b'"to":"5511999999999","kind":"text","status":"delivered",'
    b'"waMessageId":"WAMID...","error":null,'
    b'"timestamp":"2026-06-27T18:30:00.000Z"}'
)
GATEWAY_STATUS_SIGNATURE: str = (
    "sha256=2ece7a5f319b5885f563c5bffe9c4f5f91ba2b4e58bc87ae83843daab38b4830"
)


class FakeZapMessageModel(ZapInboundMessageMixin, BaseModel):
    """Inbound table for ``FakeZapClient`` + ``ZapInbox`` integration tests."""

    __tablename__ = "test_fake_zap_messages"


class FakeZapDeliveryModel(ZapDeliveryMixin, BaseModel):
    """Delivery table for ``FakeZapClient`` + ``ZapInbox`` integration tests."""

    __tablename__ = "test_fake_zap_deliveries"


class TestExports:
    """Symbols are re-exported identically from ``testing`` and ``testing.fakes``."""

    def test_reexports_match_between_testing_and_fakes(self) -> None:
        """Both namespaces expose the exact same objects."""
        assert sdk_testing.FakeZapClient is FakeZapClient
        assert sdk_testing.ZapSentText is ZapSentText
        assert sdk_testing.sign_zap_webhook is sign_zap_webhook
        assert sdk_testing.make_zap_inbound is make_zap_inbound
        assert sdk_testing.make_zap_status is make_zap_status


class TestFakeZapClientSendText:
    """``FakeZapClient.send_text`` mirrors gateway deduplication and modes."""

    async def test_is_subclass_of_zap_client(self) -> None:
        """``FakeZapClient`` satisfies ``ZapClient`` type checks and isinstance."""
        fake = FakeZapClient()
        assert isinstance(fake, ZapClient)

    async def test_send_text_records_message_and_returns_queued(self) -> None:
        """A new send assigns sequential ids and appends a ``ZapSentText``."""
        fake = FakeZapClient()
        body = SendTextRequest(to="5511999999999", text="Oi", reply_to="M1")

        accepted = await fake.send_text(body=body, idempotency_key="reply_M1")

        assert accepted.id == "out-1"
        assert accepted.status == AcceptedResponseStatus.QUEUED
        assert accepted.deduped is False
        assert fake.calls == ["send_text"]
        assert fake.sent == [
            ZapSentText(
                body=body,
                to="5511999999999",
                text="Oi",
                reply_to="M1",
                idempotency_key="reply_M1",
                outbound_id="out-1",
                status=AcceptedResponseStatus.QUEUED,
            )
        ]
        assert fake.sent_to("5511999999999") == fake.sent
        assert fake.sent_to("5521988887777") == []

    async def test_deduplicates_by_idempotency_key(self) -> None:
        """Repeating a key returns the same id with ``deduped=True``."""
        fake = FakeZapClient()
        first = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k1",
        )
        second = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k1",
        )
        third = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Outro"),
            idempotency_key="k2",
        )

        assert first.id == "out-1"
        assert first.deduped is False
        assert second.id == "out-1"
        assert second.status == AcceptedResponseStatus.QUEUED
        assert second.deduped is True
        assert third.id == "out-2"
        assert third.deduped is False
        assert len(fake.sent) == 2
        assert fake.calls == ["send_text", "send_text", "send_text"]

    async def test_without_idempotency_key_never_deduplicates(self) -> None:
        """Calls with ``idempotency_key=None`` always enqueue a fresh row."""
        fake = FakeZapClient(id_prefix="zap-")
        first = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi")
        )
        second = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi")
        )

        assert (first.id, first.deduped) == ("zap-1", False)
        assert (second.id, second.deduped) == ("zap-2", False)
        assert len(fake.sent) == 2

    async def test_failed_status_mode(self) -> None:
        """Configured with ``FAILED``, answers ``failed`` and preserves it on retry."""
        fake = FakeZapClient(status=AcceptedResponseStatus.FAILED)
        first = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k-fail",
        )
        second = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k-fail",
        )

        assert first.id == "out-1"
        assert first.status == AcceptedResponseStatus.FAILED
        assert first.deduped is False
        assert second.id == "out-1"
        assert second.status == AcceptedResponseStatus.FAILED
        assert second.deduped is True

    @pytest.mark.parametrize(
        "fake",
        [
            pytest.param(FakeZapClient(persistent=False), id="persistent-false"),
            pytest.param(FakeZapClient(status=None), id="status-none"),
        ],
    )
    async def test_non_persistent_mode(self, fake: FakeZapClient) -> None:
        """Non-persistent mode returns ``id=None, status=None, deduped=False``."""
        first = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k-inline",
        )
        second = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k-inline",
        )

        assert (first.id, first.status, first.deduped) == (None, None, False)
        assert (second.id, second.status, second.deduped) == (None, None, False)
        assert len(fake.sent) == 2
        assert fake.sent[0].outbound_id is None
        assert fake.sent[0].status is None

    async def test_missing_body_raises_value_error(self) -> None:
        """Calling ``send_text`` with ``body=None`` fails fast."""
        fake = FakeZapClient()
        with pytest.raises(ValueError, match="body is required"):
            await fake.send_text(body=None, idempotency_key="k1")
        assert fake.sent == []

    async def test_fail_next_raises_without_recording_send(self) -> None:
        """Queued errors from ``fail_next`` fire in order before mutating state."""
        fake = FakeZapClient()
        request = httpx.Request("POST", "http://zap.fake/message/send-text")
        response = httpx.Response(503, request=request)
        error = httpx.HTTPStatusError("unavailable", request=request, response=response)
        fake.fail_next(error)

        with pytest.raises(httpx.HTTPStatusError) as raised:
            await fake.send_text(
                body=SendTextRequest(to="5511999999999", text="Oi"),
                idempotency_key="k1",
            )
        assert raised.value.response.status_code == 503
        assert fake.sent == []

        accepted = await fake.send_text(
            body=SendTextRequest(to="5511999999999", text="Oi"),
            idempotency_key="k1",
        )
        assert accepted.id == "out-1"
        assert accepted.deduped is False
        assert len(fake.sent) == 1


class TestFakeZapClientMedia:
    """``FakeZapClient.get_message_media`` serves seeded bytes or raises 404."""

    async def test_returns_seeded_bytes(self) -> None:
        """Media passed to ``__init__`` or ``set_media`` is returned undecoded."""
        png: bytes = b"\x89PNG\r\n\x1a\nimg"
        ogg: bytes = b"OggSaudio"
        fake = FakeZapClient(media={"IMG-1": png})
        fake.set_media("AUD-1", ogg)

        assert await fake.get_message_media("IMG-1") == png
        assert await fake.get_message_media("AUD-1") == ogg
        assert fake.calls == ["get_message_media", "get_message_media"]

    async def test_absent_media_raises_404_http_status_error(self) -> None:
        """Asking for an unseeded id raises ``httpx.HTTPStatusError`` with 404."""
        fake = FakeZapClient()
        with pytest.raises(httpx.HTTPStatusError) as raised:
            await fake.get_message_media("MISSING-1")
        assert raised.value.response.status_code == 404
        assert "MISSING-1" in str(raised.value)

    @pytest.mark.parametrize("bad_id", ["", ".", ".."])
    async def test_invalid_path_segment_raises_value_error(self, bad_id: str) -> None:
        """Empty and dot segments raise ``ValueError``, matching ``ZapClient``."""
        fake = FakeZapClient()
        with pytest.raises(ValueError, match="invalid path segment"):
            await fake.get_message_media(bad_id)

    async def test_fail_next_applies_to_get_message_media(self) -> None:
        """``fail_next`` interrupts ``get_message_media`` before lookup."""
        fake = FakeZapClient(media={"IMG-1": b"bytes"})
        fake.fail_next(RuntimeError("gateway timeout"))

        with pytest.raises(RuntimeError, match="gateway timeout"):
            await fake.get_message_media("IMG-1")
        assert await fake.get_message_media("IMG-1") == b"bytes"


class TestWebhookHelpers:
    """``sign_zap_webhook``, ``make_zap_inbound`` and ``make_zap_status``."""

    def test_sign_matches_gateway_vectors(self) -> None:
        """Output equals the signatures computed by zap-api's own ``signPayload``."""
        assert (
            sign_zap_webhook(GATEWAY_INBOUND_BODY, GATEWAY_SECRET)
            == GATEWAY_INBOUND_SIGNATURE
        )
        assert (
            sign_zap_webhook(GATEWAY_STATUS_BODY, GATEWAY_SECRET.encode("utf-8"))
            == GATEWAY_STATUS_SIGNATURE
        )
        assert sign_zap_webhook(b"{}", "s").startswith(ZAP_WEBHOOK_SIGNATURE_PREFIX)

    @pytest.mark.parametrize("secret", ["", "   ", b"", b"   "])
    def test_sign_rejects_empty_secret(self, secret: str | bytes) -> None:
        """Empty secret raises ``ValueError`` instead of signing."""
        with pytest.raises(ValueError, match="must not be empty"):
            sign_zap_webhook(b"{}", secret)

    def test_sign_passes_real_webhook_verifier(self) -> None:
        """Signature from ``sign_zap_webhook`` verifies with ``webhook_verifier``."""
        body = (
            make_zap_inbound(message_id="V1", text="Olá")
            .model_dump_json(by_alias=True)
            .encode("utf-8")
        )
        signature = sign_zap_webhook(body, "secret-123")

        assert webhook_verifier("secret-123").verify(body, signature) is True
        assert webhook_verifier("other").verify(body, signature) is False

    async def test_roundtrip_with_make_zap_webhook_dependency(self) -> None:
        """Signed helper payloads pass ``make_zap_webhook_dependency``."""
        secret = "route-secret"
        app = FastAPI()
        verify = make_zap_webhook_dependency(secret=secret)

        @app.post("/webhooks/zap")
        async def receive(
            delivery: ZapWebhookDelivery = Depends(verify),
        ) -> dict[str, str | None]:
            """Echo parsed event and identifier."""
            return {
                "event": delivery.event.value if delivery.event else None,
                "inbound_id": delivery.inbound.message_id if delivery.inbound else None,
                "status_id": delivery.status.id if delivery.status else None,
                "status": delivery.status.status if delivery.status else None,
            }

        inbound_body = (
            make_zap_inbound(message_id="RT-1", text="  preservado  ")
            .model_dump_json(by_alias=True)
            .encode("utf-8")
        )
        status_body = (
            make_zap_status(
                id="out-42",
                status=AcceptedResponseStatus.READ,
                wa_message_id="WAMID-42",
            )
            .model_dump_json(by_alias=True)
            .encode("utf-8")
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://t"
        ) as client:
            r_in = await client.post(
                "/webhooks/zap",
                content=inbound_body,
                headers={
                    ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(inbound_body, secret)
                },
            )
            r_st = await client.post(
                "/webhooks/zap",
                content=status_body,
                headers={
                    ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(status_body, secret)
                },
            )
            r_bad = await client.post(
                "/webhooks/zap",
                content=inbound_body,
                headers={
                    ZAP_WEBHOOK_SIGNATURE_HEADER: sign_zap_webhook(
                        inbound_body, "wrong"
                    )
                },
            )

        assert r_in.status_code == 200
        assert r_in.json() == {
            "event": "message.received",
            "inbound_id": "RT-1",
            "status_id": None,
            "status": None,
        }
        assert r_st.status_code == 200
        assert r_st.json() == {
            "event": "message.read",
            "inbound_id": None,
            "status_id": "out-42",
            "status": "read",
        }
        assert r_bad.status_code == 401

    def test_make_zap_inbound_defaults_and_overrides(self) -> None:
        """``make_zap_inbound`` provides valid defaults and accepts overrides."""
        default_msg: ZapInboundMessage = make_zap_inbound()
        assert default_msg.event == ZapWebhookEventEnum.MESSAGE_RECEIVED
        assert default_msg.message_id == "msg-1"
        assert default_msg.from_server is ZapJidServerEnum.USER
        assert default_msg.chat_key == "5511999999999"
        assert default_msg.text == "Hello!"
        assert default_msg.timestamp.tzinfo is not None

        custom_ts = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        audio_msg = make_zap_inbound(
            message_id="AUD-9",
            from_="145848633667620@lid",
            chat_key=None,
            push_name=None,
            text=None,
            media_type=ZapInboundMediaTypeEnum.AUDIO,
            media_url="/message/AUD-9/media",
            timestamp=custom_ts,
        )
        assert audio_msg.from_server is ZapJidServerEnum.LID
        assert audio_msg.chat_key is None
        assert audio_msg.media_type == ZapInboundMediaTypeEnum.AUDIO
        assert audio_msg.media_url == "/message/AUD-9/media"
        assert audio_msg.timestamp == custom_ts

    @pytest.mark.parametrize(
        ("status", "expected_event"),
        [
            (AcceptedResponseStatus.SENT, ZapWebhookEventEnum.MESSAGE_SENT),
            (AcceptedResponseStatus.DELIVERED, ZapWebhookEventEnum.MESSAGE_DELIVERED),
            (AcceptedResponseStatus.READ, ZapWebhookEventEnum.MESSAGE_READ),
            (AcceptedResponseStatus.FAILED, ZapWebhookEventEnum.MESSAGE_FAILED),
        ],
    )
    def test_make_zap_status_derives_event(
        self,
        status: AcceptedResponseStatus,
        expected_event: ZapWebhookEventEnum,
    ) -> None:
        """``make_zap_status`` derives ``message.<status>`` by default."""
        callback: ZapStatusCallback = make_zap_status(
            id="out-9",
            status=status,
            kind=ZapOutboundKindEnum.IMAGE,
            error="boom" if status is AcceptedResponseStatus.FAILED else None,
        )
        assert callback.event == expected_event
        assert callback.status == status
        assert callback.kind == ZapOutboundKindEnum.IMAGE

    @pytest.mark.parametrize(
        "non_callback_status",
        [AcceptedResponseStatus.QUEUED, AcceptedResponseStatus.SENDING],
    )
    def test_make_zap_status_rejects_non_callback_status_without_event(
        self, non_callback_status: AcceptedResponseStatus
    ) -> None:
        """``queued`` and ``sending`` require an explicit ``event``."""
        with pytest.raises(ValueError, match="has no webhook event"):
            make_zap_status(status=non_callback_status)


class TestZapInboxEndToEnd:
    """``FakeZapClient`` plugs directly into ``ZapInbox`` with no HTTP layer."""

    async def test_full_inbox_flow(self, session: AsyncSession) -> None:
        """Claim, reply, deduplicate, fetch media and track status transitions."""
        fake = FakeZapClient(media={"AUD-1": b"OggS-bytes"})
        inbox: ZapInbox[FakeZapMessageModel, FakeZapDeliveryModel] = ZapInbox(
            BaseRepository(session, model=FakeZapMessageModel),
            BaseRepository(session, model=FakeZapDeliveryModel),
            fake,
        )

        msg = make_zap_inbound(message_id="M1", text="Oi!")
        assert await inbox.claim(msg) is ZapInboundOutcomeEnum.STORED
        assert await inbox.claim(msg) is ZapInboundOutcomeEnum.DUPLICATE

        group = make_zap_inbound(
            message_id="G1", from_="120363000000000000@g.us", chat_key=None
        )
        assert await inbox.claim(group) is ZapInboundOutcomeEnum.SKIPPED

        lost = make_zap_inbound(
            message_id="L1",
            text=None,
            media_type=ZapInboundMediaTypeEnum.AUDIO,
            media_url=None,
        )
        assert await inbox.claim(lost) is ZapInboundOutcomeEnum.MEDIA_LOST

        assert msg.chat_key is not None
        first_reply = await inbox.send_reply(msg.chat_key, msg.message_id, "Recebido!")
        retry_reply = await inbox.send_reply(msg.chat_key, msg.message_id, "Recebido!")
        assert first_reply.id == "out-1"
        assert first_reply.deduped is False
        assert retry_reply.id == "out-1"
        assert retry_reply.deduped is True
        assert len(fake.sent) == 1
        assert fake.sent[0].reply_to == "M1"
        assert fake.sent[0].idempotency_key == "reply_M1"
        assert await inbox.deliveries.count() == 1

        assert await inbox.get_message_media("AUD-1") == b"OggS-bytes"
        with pytest.raises(httpx.HTTPStatusError) as missing:
            await inbox.get_message_media("L1")
        assert missing.value.response.status_code == 404

        assert (
            await inbox.track(
                make_zap_status(id="out-1", status=AcceptedResponseStatus.DELIVERED)
            )
            is ZapStatusOutcomeEnum.APPLIED
        )
        assert (
            await inbox.track(
                make_zap_status(id="out-1", status=AcceptedResponseStatus.SENT)
            )
            is ZapStatusOutcomeEnum.STALE
        )
        row = await inbox.deliveries.get({"outbound_id": "out-1"})
        assert row.status == AcceptedResponseStatus.DELIVERED

    async def test_inbox_failed_and_non_persistent_modes(
        self, session: AsyncSession
    ) -> None:
        """``FAILED`` raises ``ZapSendFailedException``; non-persistent keys by key."""
        failed_inbox: ZapInbox[FakeZapMessageModel, FakeZapDeliveryModel] = ZapInbox(
            BaseRepository(session, model=FakeZapMessageModel),
            BaseRepository(session, model=FakeZapDeliveryModel),
            FakeZapClient(status=AcceptedResponseStatus.FAILED),
        )
        with pytest.raises(ZapSendFailedException):
            await failed_inbox.send_text(
                "5511999999999", "Oi", idempotency_key="k-failed"
            )
        assert await failed_inbox.deliveries.count() == 0

        inline_inbox: ZapInbox[FakeZapMessageModel, FakeZapDeliveryModel] = ZapInbox(
            BaseRepository(session, model=FakeZapMessageModel),
            BaseRepository(session, model=FakeZapDeliveryModel),
            FakeZapClient(persistent=False),
        )
        await inline_inbox.send_text("5511999999999", "Oi", idempotency_key="k-inline")
        row = await inline_inbox.deliveries.get({"idempotency_key": "k-inline"})
        assert (row.outbound_id, row.status) == ("k-inline", "sent")
