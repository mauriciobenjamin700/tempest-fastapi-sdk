"""The inbox rules: claim once, status only forward, one row per send.

Every test runs against the in-memory SQLite of the ``session`` fixture,
with the gateway played by an :class:`httpx.MockTransport` that answers
``send-text`` the way zap-api does — ``deduped=True`` when the
``idempotency-key`` repeats — so the rows written are the ones a consumer
would see.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.exceptions import ZapSendFailedException
from tempest_fastapi_sdk.integrations.messaging.zap import (
    REPLYABLE_OUTCOMES,
    ZapClient,
    ZapDeliveryMixin,
    ZapDeliveryResponseSchema,
    ZapInboundMessage,
    ZapInboundMessageMixin,
    ZapInboundMessageResponseSchema,
    ZapInboundOutcomeEnum,
    ZapInbox,
    ZapStatusCallback,
    ZapStatusOutcomeEnum,
    ZapWebhookOutcome,
    ZapWebhookResponseSchema,
    is_replyable,
)
from tempest_fastapi_sdk.utils import HTTPClient

WHEN: str = "2026-04-21T18:30:00.000Z"
"""A fixed ``timestamp`` for every body."""

USER: str = "5511999999999@s.whatsapp.net"
"""A person writing by number."""


class InboxMessageModel(ZapInboundMessageMixin, BaseModel):
    """The consumer's inbound table."""

    __tablename__ = "test_zap_inbox_messages"


class InboxDeliveryModel(ZapDeliveryMixin, BaseModel):
    """The consumer's delivery table."""

    __tablename__ = "test_zap_inbox_deliveries"


class FakeGateway:
    """Plays zap-api's ``send-text``: one outbox row per idempotency key."""

    def __init__(self, status: str = "queued") -> None:
        """Start with no row.

        Args:
            status (str): The ``status`` every ``202`` carries.
        """
        self.status: str = status
        self.rows: dict[str, str] = {}
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """Answer a send.

        Args:
            request (httpx.Request): The call the ``ZapClient`` made.

        Returns:
            httpx.Response: The ``202``, ``deduped`` on a repeated key.
        """
        key: str = request.headers["idempotency-key"]
        deduped: bool = key in self.rows
        if not deduped:
            self.rows[key] = f"out-{len(self.rows) + 1}"
            self.bodies.append(httpx.Response(200, content=request.content).json())
        return httpx.Response(
            202,
            json={"id": self.rows[key], "status": self.status, "deduped": deduped},
        )


def inbound(message_id: str, sender: str = USER, **fields: Any) -> ZapInboundMessage:
    """Build a ``message.received`` body.

    Args:
        message_id (str): The ``messageId``.
        sender (str): The raw ``from`` JID.
        **fields (Any): Extra wire fields (``chatKey``, ``text``, ...).

    Returns:
        ZapInboundMessage: The validated body.
    """
    return ZapInboundMessage.model_validate(
        {
            "event": "message.received",
            "messageId": message_id,
            "from": sender,
            "timestamp": WHEN,
            **fields,
        }
    )


def status(outbound_id: str, value: str, error: str | None = None) -> ZapStatusCallback:
    """Build a status callback body.

    Args:
        outbound_id (str): The outbox row id.
        value (str): The status reported.
        error (str | None): Why it failed.

    Returns:
        ZapStatusCallback: The validated body.
    """
    return ZapStatusCallback.model_validate(
        {
            "event": f"message.{value}",
            "id": outbound_id,
            "consumer": "tests",
            "to": "5511999999999",
            "kind": "text",
            "status": value,
            "error": error,
            "timestamp": WHEN,
        }
    )


@pytest.fixture
def gateway() -> FakeGateway:
    """A gateway accepting every send as ``queued``.

    Returns:
        FakeGateway: The fake.
    """
    return FakeGateway()


@pytest_asyncio.fixture
async def inbox(
    session: AsyncSession, gateway: FakeGateway
) -> AsyncIterator[ZapInbox[InboxMessageModel, InboxDeliveryModel]]:
    """An inbox over the in-memory tables and the fake gateway.

    Args:
        session (AsyncSession): The test session.
        gateway (FakeGateway): The fake gateway.

    Yields:
        ZapInbox[InboxMessageModel, InboxDeliveryModel]: The inbox.
    """
    async with HTTPClient(
        base_url="http://zap", transport=httpx.MockTransport(gateway)
    ) as http:
        yield ZapInbox(
            BaseRepository(session, model=InboxMessageModel),
            BaseRepository(session, model=InboxDeliveryModel),
            ZapClient(http),
        )


class TestClaim:
    """An inbound message is stored once, and only from a person."""

    async def test_text_is_stored(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A first delivery stores the row with every column."""
        outcome = await inbox.claim(
            inbound("A1", chatKey="5511999999999", pushName="Fulano", text="Oi")
        )
        assert outcome is ZapInboundOutcomeEnum.STORED
        row = await inbox.messages.get({"message_id": "A1"})
        assert (row.chat_key, row.push_name, row.text) == (
            "5511999999999",
            "Fulano",
            "Oi",
        )

    async def test_redelivery_is_duplicate(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """The same ``messageId`` twice is one row and a ``duplicate``."""
        await inbox.claim(inbound("A1", chatKey="5511999999999", text="Oi"))
        outcome = await inbox.claim(inbound("A1", chatKey="5511999999999", text="Oi"))
        assert outcome is ZapInboundOutcomeEnum.DUPLICATE
        assert await inbox.messages.count() == 1

    async def test_group_is_skipped(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A group message is not stored."""
        outcome = await inbox.claim(inbound("G1", "120363000000000000@g.us"))
        assert outcome is ZapInboundOutcomeEnum.SKIPPED
        assert await inbox.messages.count() == 0

    async def test_media_without_url_is_lost(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """Media announced without ``mediaUrl`` is stored as ``media-lost``."""
        outcome = await inbox.claim(
            inbound("A3", chatKey="5511999999999", mediaType="audio")
        )
        assert outcome is ZapInboundOutcomeEnum.MEDIA_LOST
        row = await inbox.messages.get({"message_id": "A3"})
        assert (row.media_type, row.text) == ("audio", None)

    async def test_unmapped_lid_is_stored_without_chat_key(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A LID the gateway could not map is stored with ``chat_key`` null."""
        outcome = await inbox.claim(inbound("L1", "145848633667620@lid", text="oi"))
        assert outcome is ZapInboundOutcomeEnum.STORED
        row = await inbox.messages.get({"message_id": "L1"})
        assert row.chat_key is None

    async def test_long_text_is_stored_whole(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """``text`` has no 255-character ceiling."""
        await inbox.claim(inbound("A5", chatKey="5511999999999", text="a" * 4000))
        row = await inbox.messages.get({"message_id": "A5"})
        assert len(row.text or "") == 4000


class TestTrack:
    """A status only moves forward, and an unknown id is created."""

    async def test_forward_status_is_applied(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """``delivered`` over the ``queued`` of the send is applied."""
        accepted = await inbox.send_text(
            "5511999999999", "oi", idempotency_key="reply-A1"
        )
        assert accepted.id is not None
        outcome = await inbox.track(status(accepted.id, "delivered"))
        assert outcome is ZapStatusOutcomeEnum.APPLIED
        row = await inbox.deliveries.get({"outbound_id": accepted.id})
        assert row.status == "delivered"

    async def test_late_status_is_stale(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A ``sent`` arriving after the ``read`` does not step down."""
        await inbox.track(status("out-9", "read"))
        outcome = await inbox.track(status("out-9", "sent"))
        assert outcome is ZapStatusOutcomeEnum.STALE
        row = await inbox.deliveries.get({"outbound_id": "out-9"})
        assert row.status == "read"

    async def test_unknown_id_creates_the_row(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A callback that beats the send's commit is stored, not refused."""
        outcome = await inbox.track(status("out-7", "sent"))
        assert outcome is ZapStatusOutcomeEnum.APPLIED
        row = await inbox.deliveries.get({"outbound_id": "out-7"})
        assert (row.status, row.chat_key, row.idempotency_key) == (
            "sent",
            "5511999999999",
            None,
        )

    async def test_failed_keeps_the_error(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """``failed`` over ``sent`` stores why."""
        await inbox.track(status("out-3", "sent"))
        await inbox.track(status("out-3", "failed", error="not on WhatsApp"))
        row = await inbox.deliveries.get({"outbound_id": "out-3"})
        assert (row.status, row.error) == ("failed", "not on WhatsApp")

    async def test_failed_does_not_overwrite_delivered(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A ``delivered`` already proves arrival; ``failed`` is stale."""
        await inbox.track(status("out-4", "delivered"))
        outcome = await inbox.track(status("out-4", "failed", error="late"))
        assert outcome is ZapStatusOutcomeEnum.STALE
        row = await inbox.deliveries.get({"outbound_id": "out-4"})
        assert (row.status, row.error) == ("delivered", None)


class RacingRepository(BaseRepository[InboxDeliveryModel]):
    """Repository that misses the row on the first lookups, as a race would.

    Stands for the other replica that inserted the same row between this
    one's ``get_or_none`` and its ``add``.
    """

    def __init__(self, session: AsyncSession, misses: int) -> None:
        """Bind the session and how many lookups come back empty.

        Args:
            session (AsyncSession): The test session.
            misses (int): Lookups answered ``None`` before the real ones.
        """
        super().__init__(session, model=InboxDeliveryModel)
        self.misses: int = misses

    async def get_or_none(
        self,
        filters: dict[str, Any],
        for_update: bool = False,
        with_: list[str] | None = None,
        where: Any = None,
    ) -> InboxDeliveryModel | None:
        """Answer ``None`` for the first ``misses`` calls, then look up.

        Args:
            filters (dict[str, Any]): The lookup.
            for_update (bool): Forwarded.
            with_ (list[str] | None): Forwarded.
            where (Any): Forwarded.

        Returns:
            InboxDeliveryModel | None: ``None`` while racing, then the row.
        """
        if self.misses > 0:
            self.misses -= 1
            return None
        return await super().get_or_none(
            filters, for_update=for_update, with_=with_, where=where
        )


async def racing_inbox(
    session: AsyncSession, http: HTTPClient, misses: int
) -> ZapInbox[InboxMessageModel, InboxDeliveryModel]:
    """Build an inbox whose delivery lookups lose the race ``misses`` times.

    Args:
        session (AsyncSession): The test session.
        http (HTTPClient): The transport to the fake gateway.
        misses (int): Lookups answered ``None``.

    Returns:
        ZapInbox[InboxMessageModel, InboxDeliveryModel]: The inbox.
    """
    return ZapInbox(
        BaseRepository(session, model=InboxMessageModel),
        RacingRepository(session, misses),
        ZapClient(http),
    )


class TestRace:
    """The loser of an insert race re-reads the row instead of failing."""

    async def test_track_loser_applies_the_ladder(
        self, session: AsyncSession, gateway: FakeGateway
    ) -> None:
        """A callback that loses the insert still advances the stored row."""
        async with HTTPClient(
            base_url="http://zap", transport=httpx.MockTransport(gateway)
        ) as http:
            await (await racing_inbox(session, http, 0)).track(status("out-1", "sent"))
            outcome = await (await racing_inbox(session, http, 1)).track(
                status("out-1", "delivered")
            )
            row = await BaseRepository(session, model=InboxDeliveryModel).get(
                {"outbound_id": "out-1"}
            )
        assert outcome is ZapStatusOutcomeEnum.APPLIED
        assert row.status == "delivered"

    async def test_send_loser_attaches_its_key(
        self, session: AsyncSession, gateway: FakeGateway
    ) -> None:
        """A send that loses the insert to a callback attaches its key."""
        async with HTTPClient(
            base_url="http://zap", transport=httpx.MockTransport(gateway)
        ) as http:
            await (await racing_inbox(session, http, 0)).track(
                status("out-1", "delivered")
            )
            await (await racing_inbox(session, http, 2)).send_text(
                "5511999999999", "oi", idempotency_key="reply-A1"
            )
            repo = BaseRepository(session, model=InboxDeliveryModel)
            row = await repo.get({"outbound_id": "out-1"})
            count = await repo.count()
        assert (row.status, row.idempotency_key, count) == ("delivered", "reply-A1", 1)


class TestSendText:
    """A send is recorded once per idempotency key."""

    async def test_send_records_the_delivery(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
    ) -> None:
        """The row is keyed by the ``202``'s id and carries the key."""
        await inbox.send_text(
            "5511999999999", "oi", idempotency_key="reply-A1", reply_to="A1"
        )
        row = await inbox.deliveries.get({"idempotency_key": "reply-A1"})
        assert (row.outbound_id, row.chat_key, row.status) == (
            "out-1",
            "5511999999999",
            "queued",
        )
        assert gateway.bodies == [
            {"to": "5511999999999", "text": "oi", "replyTo": "A1"}
        ]

    async def test_retry_is_one_row(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
    ) -> None:
        """The retry is ``deduped`` by the gateway and adds no row here."""
        await inbox.send_text("5511999999999", "oi", idempotency_key="reply-A1")
        accepted = await inbox.send_text(
            "5511999999999", "oi", idempotency_key="reply-A1"
        )
        assert accepted.deduped is True
        assert len(gateway.bodies) == 1
        assert await inbox.deliveries.count() == 1

    async def test_failed_send_raises_and_records_nothing(
        self, session: AsyncSession
    ) -> None:
        """A ``202`` already ``failed`` raises and writes no row."""
        async with HTTPClient(
            base_url="http://zap",
            transport=httpx.MockTransport(FakeGateway(status="failed")),
        ) as http:
            inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel] = ZapInbox(
                BaseRepository(session, model=InboxMessageModel),
                BaseRepository(session, model=InboxDeliveryModel),
                ZapClient(http),
            )
            with pytest.raises(ZapSendFailedException) as raised:
                await inbox.send_text("5511999999999", "oi", idempotency_key="k1")
        assert raised.value.status_code == 502
        assert raised.value.details == {"idempotency_key": "k1"}
        assert await inbox.deliveries.count() == 0

    async def test_inline_send_starts_at_sent(self, session: AsyncSession) -> None:
        """A ``202`` with null ``id``/``status`` keys by the key, at ``sent``."""

        def inline(_: httpx.Request) -> httpx.Response:
            """Answer as a gateway without persistence.

            Returns:
                httpx.Response: A ``202`` with ``id`` and ``status`` null.
            """
            return httpx.Response(
                202, json={"id": None, "status": None, "deduped": False}
            )

        async with HTTPClient(
            base_url="http://zap", transport=httpx.MockTransport(inline)
        ) as http:
            inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel] = ZapInbox(
                BaseRepository(session, model=InboxMessageModel),
                BaseRepository(session, model=InboxDeliveryModel),
                ZapClient(http),
            )
            await inbox.send_text("5511999999999", "oi", idempotency_key="k1")
        row = await inbox.deliveries.get({"idempotency_key": "k1"})
        assert (row.outbound_id, row.status) == ("k1", "sent")

    async def test_callback_before_send_is_not_stepped_down(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A ``delivered`` stored first survives the ``queued`` of the send."""
        await inbox.track(status("out-1", "delivered"))
        await inbox.send_text("5511999999999", "oi", idempotency_key="reply-A1")
        row = await inbox.deliveries.get({"outbound_id": "out-1"})
        assert (row.status, row.idempotency_key) == ("delivered", "reply-A1")
        assert await inbox.deliveries.count() == 1


class TestIsReplyable:
    """Only freshly stored messages with a resolved chat_key can be answered."""

    def test_replyable_outcomes_constant(self) -> None:
        """``REPLYABLE_OUTCOMES`` contains only ``STORED`` and ``MEDIA_LOST``."""
        expected: frozenset[ZapInboundOutcomeEnum] = frozenset(
            {ZapInboundOutcomeEnum.STORED, ZapInboundOutcomeEnum.MEDIA_LOST}
        )
        assert expected == REPLYABLE_OUTCOMES

    @pytest.mark.parametrize(
        ("outcome", "expected"),
        [
            (ZapInboundOutcomeEnum.STORED, True),
            (ZapInboundOutcomeEnum.MEDIA_LOST, True),
            (ZapInboundOutcomeEnum.DUPLICATE, False),
            (ZapInboundOutcomeEnum.SKIPPED, False),
        ],
    )
    def test_all_outcomes_with_text_and_chat_key(
        self, outcome: ZapInboundOutcomeEnum, expected: bool
    ) -> None:
        """Each ``ZapInboundOutcomeEnum`` member matches ``REPLYABLE_OUTCOMES``."""
        message = inbound("M1", chatKey="5511999999999", text="Oi")
        assert is_replyable(outcome, message) is expected

    @pytest.mark.parametrize("require_text", [True, False])
    def test_unmapped_lid_without_chat_key_is_never_replyable(
        self, require_text: bool
    ) -> None:
        """An unresolved ``@lid`` has ``chat_key=None`` and cannot be answered."""
        message = inbound("L1", "145848633667620@lid", text="Oi")
        assert (
            is_replyable(
                ZapInboundOutcomeEnum.STORED, message, require_text=require_text
            )
            is False
        )

    def test_empty_chat_key_is_not_replyable(self) -> None:
        """An empty ``chat_key`` is treated as unresolved."""
        message = inbound("M2", chatKey="", text="Oi")
        assert is_replyable(ZapInboundOutcomeEnum.STORED, message) is False

    def test_media_with_caption_is_replyable(self) -> None:
        """Media carrying a caption satisfies ``require_text=True``."""
        message = inbound(
            "M3",
            chatKey="5511999999999",
            mediaType="image",
            mediaUrl="/message/M3/media",
            text="Olha essa foto",
        )
        assert is_replyable(ZapInboundOutcomeEnum.STORED, message) is True
        assert is_replyable(ZapInboundOutcomeEnum.MEDIA_LOST, message) is True

    def test_media_without_caption_respects_require_text(self) -> None:
        """Captionless media requires ``require_text=False`` to be replyable."""
        message = inbound(
            "M4",
            chatKey="5511999999999",
            mediaType="audio",
            mediaUrl="/message/M4/media",
        )
        assert is_replyable(ZapInboundOutcomeEnum.STORED, message) is False
        assert (
            is_replyable(ZapInboundOutcomeEnum.STORED, message, require_text=False)
            is True
        )
        assert (
            is_replyable(ZapInboundOutcomeEnum.MEDIA_LOST, message, require_text=False)
            is True
        )

    def test_empty_text_respects_require_text(self) -> None:
        """An empty string ``text`` is rejected when ``require_text=True``."""
        message = inbound("M5", chatKey="5511999999999", text="")
        assert is_replyable(ZapInboundOutcomeEnum.STORED, message) is False
        assert (
            is_replyable(ZapInboundOutcomeEnum.STORED, message, require_text=False)
            is True
        )


class TestSendReply:
    """Idempotent reply quoting ``message_id`` and rejecting raw JIDs."""

    async def test_send_reply_quotes_message_with_default_prefix(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
    ) -> None:
        """``send_reply`` sets ``replyTo`` and ``idempotency_key=reply_<id>``."""
        accepted = await inbox.send_reply("5511999999999", "MSG-1", "Recebido!")
        assert accepted.id == "out-1"
        assert accepted.deduped is False
        assert gateway.bodies == [
            {"to": "5511999999999", "text": "Recebido!", "replyTo": "MSG-1"}
        ]
        row = await inbox.deliveries.get({"idempotency_key": "reply_MSG-1"})
        assert (row.outbound_id, row.chat_key, row.status) == (
            "out-1",
            "5511999999999",
            "queued",
        )

    async def test_send_reply_custom_key_prefix(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
    ) -> None:
        """``key_prefix`` customizes the generated idempotency key."""
        await inbox.send_reply("5511999999999", "MSG-2", "Oi!", key_prefix="welcome_")
        row = await inbox.deliveries.get({"idempotency_key": "welcome_MSG-2"})
        assert row.outbound_id == "out-1"
        assert gateway.bodies == [
            {"to": "5511999999999", "text": "Oi!", "replyTo": "MSG-2"}
        ]

    async def test_send_reply_retry_is_idempotent(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
    ) -> None:
        """Calling ``send_reply`` twice for the same message dedupes on the gateway."""
        await inbox.send_reply("5511999999999", "MSG-3", "Oi!")
        second = await inbox.send_reply("5511999999999", "MSG-3", "Oi!")
        assert second.deduped is True
        assert len(gateway.bodies) == 1
        assert await inbox.deliveries.count() == 1

    @pytest.mark.parametrize(
        "raw_jid",
        [
            "5511999999999@s.whatsapp.net",
            "145848633667620@lid",
            "120363000000000000@g.us",
        ],
    )
    async def test_send_reply_rejects_raw_jid_before_gateway(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
        raw_jid: str,
    ) -> None:
        """A raw JID containing ``@`` raises ``ValueError`` without hitting HTTP."""
        with pytest.raises(ValueError, match="raw JID"):
            await inbox.send_reply(raw_jid, "MSG-4", "Oi!")
        assert gateway.bodies == []
        assert await inbox.deliveries.count() == 0

    @pytest.mark.parametrize(
        ("chat_key", "message_id"),
        [
            ("", "MSG-5"),
            ("   ", "MSG-5"),
            ("5511999999999", ""),
            ("5511999999999", "   "),
        ],
    )
    async def test_send_reply_rejects_empty_identifiers(
        self,
        inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel],
        gateway: FakeGateway,
        chat_key: str,
        message_id: str,
    ) -> None:
        """Empty ``chat_key`` or ``message_id`` raises ``ValueError``."""
        with pytest.raises(ValueError):
            await inbox.send_reply(chat_key, message_id, "Oi!")
        assert gateway.bodies == []
        assert await inbox.deliveries.count() == 0


class TestGetMessageMedia:
    """``ZapInbox.get_message_media`` delegates to ``ZapClient.get_message_media``."""

    async def test_returns_raw_bytes_from_gateway(self, session: AsyncSession) -> None:
        """Media bytes are returned undecoded from ``GET /message/{id}/media``."""
        seen_paths: list[str] = []
        payload: bytes = b"\x89PNG\r\n\x1a\nfake-image"

        def handler(request: httpx.Request) -> httpx.Response:
            """Serve media bytes for ``MEDIA-1``.

            Args:
                request (httpx.Request): Incoming HTTP request.

            Returns:
                httpx.Response: ``200`` with raw image bytes.
            """
            seen_paths.append(request.url.path)
            return httpx.Response(
                200, content=payload, headers={"content-type": "image/png"}
            )

        async with HTTPClient(
            base_url="http://zap", transport=httpx.MockTransport(handler)
        ) as http:
            inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel] = ZapInbox(
                BaseRepository(session, model=InboxMessageModel),
                BaseRepository(session, model=InboxDeliveryModel),
                ZapClient(http),
            )
            result: bytes = await inbox.get_message_media("MEDIA-1")
        assert result == payload
        assert seen_paths == ["/message/MEDIA-1/media"]

    async def test_propagates_404_when_media_missing(
        self, session: AsyncSession
    ) -> None:
        """A ``404`` from the gateway propagates as ``httpx.HTTPStatusError``."""

        def handler(_: httpx.Request) -> httpx.Response:
            """Answer ``404`` for missing media.

            Returns:
                httpx.Response: ``404`` error payload.
            """
            return httpx.Response(404, json={"error": "not found"})

        async with HTTPClient(
            base_url="http://zap", transport=httpx.MockTransport(handler)
        ) as http:
            inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel] = ZapInbox(
                BaseRepository(session, model=InboxMessageModel),
                BaseRepository(session, model=InboxDeliveryModel),
                ZapClient(http),
            )
            with pytest.raises(httpx.HTTPStatusError) as raised:
                await inbox.get_message_media("LOST-1")
        assert raised.value.response.status_code == 404


class TestResponseSchemas:
    """Standard response schemas validate directly from ORM mixin rows."""

    async def test_inbound_message_response_schema_from_orm(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """``ZapInboundMessageResponseSchema.model_validate`` maps every column."""
        await inbox.claim(
            inbound(
                "ORM-1",
                chatKey="5511999999999",
                pushName="Fulano",
                text="  Oi com espaço  ",
                mediaType="image",
                mediaUrl="/message/ORM-1/media",
            )
        )
        row = await inbox.messages.get({"message_id": "ORM-1"})
        schema = ZapInboundMessageResponseSchema.model_validate(row)
        assert schema.id == row.id
        assert schema.is_active is True
        assert schema.created_at.tzinfo is not None
        assert schema.updated_at.tzinfo is not None
        assert schema.message_id == "ORM-1"
        assert schema.chat_key == "5511999999999"
        assert schema.push_name == "Fulano"
        assert schema.text == "  Oi com espaço  "
        assert schema.media_type == "image"

    async def test_inbound_message_response_schema_nullable_columns(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """Nullable columns stay ``None`` when validating an unmapped LID row."""
        await inbox.claim(inbound("ORM-LID", "145848633667620@lid"))
        row = await inbox.messages.get({"message_id": "ORM-LID"})
        schema = ZapInboundMessageResponseSchema.model_validate(row)
        assert schema.message_id == "ORM-LID"
        assert schema.chat_key is None
        assert schema.push_name is None
        assert schema.text is None
        assert schema.media_type is None

    async def test_delivery_response_schema_from_orm(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """``ZapDeliveryResponseSchema.model_validate`` maps send and error rows."""
        await inbox.send_reply("5511999999999", "ORM-1", "Recebido")
        await inbox.track(status("out-1", "failed", error="not on WhatsApp"))
        row = await inbox.deliveries.get({"outbound_id": "out-1"})
        schema = ZapDeliveryResponseSchema.model_validate(row)
        assert schema.id == row.id
        assert schema.is_active is True
        assert schema.created_at.tzinfo is not None
        assert schema.outbound_id == "out-1"
        assert schema.chat_key == "5511999999999"
        assert schema.idempotency_key == "reply_ORM-1"
        assert schema.status == "failed"
        assert schema.error == "not on WhatsApp"

    async def test_delivery_response_schema_callback_first_null_key(
        self, inbox: ZapInbox[InboxMessageModel, InboxDeliveryModel]
    ) -> None:
        """A delivery created from a callback has ``idempotency_key=None``."""
        await inbox.track(status("out-cb", "sent"))
        row = await inbox.deliveries.get({"outbound_id": "out-cb"})
        schema = ZapDeliveryResponseSchema.model_validate(row)
        assert schema.outbound_id == "out-cb"
        assert schema.idempotency_key is None
        assert schema.status == "sent"
        assert schema.error is None

    @pytest.mark.parametrize(
        "outcome",
        [
            ZapInboundOutcomeEnum.STORED,
            ZapInboundOutcomeEnum.DUPLICATE,
            ZapInboundOutcomeEnum.MEDIA_LOST,
            ZapInboundOutcomeEnum.SKIPPED,
            ZapStatusOutcomeEnum.APPLIED,
            ZapStatusOutcomeEnum.STALE,
            "ignored",
        ],
    )
    def test_webhook_response_schema_accepts_every_outcome(
        self, outcome: ZapWebhookOutcome
    ) -> None:
        """``ZapWebhookResponseSchema`` accepts inbound, status and ignored."""
        schema = ZapWebhookResponseSchema(status=outcome, event="message.received")
        assert schema.status == outcome
        assert schema.event == "message.received"

    def test_webhook_response_schema_defaults_and_validation(self) -> None:
        """``event`` defaults to ``None`` and unknown ``status`` fails validation."""
        minimal = ZapWebhookResponseSchema(status="ignored")
        assert minimal.status == "ignored"
        assert minimal.event is None
        with pytest.raises(ValidationError):
            ZapWebhookResponseSchema.model_validate({"status": "unknown-outcome"})
