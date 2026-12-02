"""In-memory stand-in for ``ZapClient`` and signed webhook helpers for tests.

:class:`FakeZapClient` subclasses
:class:`~tempest_fastapi_sdk.integrations.messaging.zap.ZapClient` so it passes
directly into
:class:`~tempest_fastapi_sdk.integrations.messaging.zap.ZapInbox` and any
FastAPI dependency annotated with ``ZapClient`` without opening an
``HTTPClient`` or touching the network. It implements the two methods
``ZapInbox`` calls — :meth:`send_text` (with ``idempotency_key`` deduplication,
configurable response status and non-persistent mode) and
:meth:`get_message_media` (backed by an in-memory map, answering ``404`` when
absent) — and inherits :meth:`fail_next` and :attr:`calls` from
:class:`_Steerable`.

The module also provides :func:`sign_zap_webhook`, :func:`make_zap_inbound`
and :func:`make_zap_status` so test suites can build and sign zap-api webhook
deliveries without reimplementing HMAC headers or raw wire dicts.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from tempest_fastapi_sdk.integrations.messaging.zap.client import ZapClient
from tempest_fastapi_sdk.integrations.messaging.zap.schemas import (
    AcceptedResponse,
    AcceptedResponseStatus,
    SendTextRequest,
)
from tempest_fastapi_sdk.integrations.messaging.zap.webhooks import (
    ZAP_WEBHOOK_SIGNATURE_PREFIX,
    ZapInboundMediaTypeEnum,
    ZapInboundMessage,
    ZapOutboundKindEnum,
    ZapStatusCallback,
    ZapWebhookEventEnum,
)
from tempest_fastapi_sdk.testing.fakes._control import _Steerable

_DEFAULT_TIMESTAMP: datetime = datetime(2026, 4, 21, 18, 30, tzinfo=UTC)
_DEFAULT_PHONE: str = "5511999999999"
_DEFAULT_JID: str = f"{_DEFAULT_PHONE}@s.whatsapp.net"
_STATUS_EVENT_MAP: dict[AcceptedResponseStatus, ZapWebhookEventEnum] = {
    AcceptedResponseStatus.SENT: ZapWebhookEventEnum.MESSAGE_SENT,
    AcceptedResponseStatus.DELIVERED: ZapWebhookEventEnum.MESSAGE_DELIVERED,
    AcceptedResponseStatus.READ: ZapWebhookEventEnum.MESSAGE_READ,
    AcceptedResponseStatus.FAILED: ZapWebhookEventEnum.MESSAGE_FAILED,
}


@dataclass(frozen=True, slots=True)
class ZapSentText:
    """One text message accepted by :class:`FakeZapClient`.

    Deduplicated retries with an already-seen ``idempotency_key`` do not append
    a second record here, mirroring the real gateway's outbox behavior.

    Attributes:
        body (SendTextRequest): The request model passed to
            :meth:`FakeZapClient.send_text`.
        to (str): Recipient phone digits, copied from ``body.to``.
        text (str): Message body, copied from ``body.text``.
        reply_to (str | None): Quoted WhatsApp message id, copied from
            ``body.reply_to``.
        idempotency_key (str | None): The idempotency key passed to
            ``send_text``, when given.
        outbound_id (str | None): The ``id`` returned in
            :class:`AcceptedResponse`, or ``None`` in non-persistent mode.
        status (AcceptedResponseStatus | None): The ``status`` returned in
            :class:`AcceptedResponse`, or ``None`` in non-persistent mode.
    """

    body: SendTextRequest
    to: str
    text: str
    reply_to: str | None = None
    idempotency_key: str | None = None
    outbound_id: str | None = None
    status: AcceptedResponseStatus | None = None


class FakeZapClient(_Steerable, ZapClient):
    """In-memory stand-in for :class:`ZapClient` covering ``ZapInbox`` seams.

    Subclasses :class:`ZapClient` without opening an ``HTTPClient`` so it fits
    anywhere a service expects ``ZapClient`` (including :class:`ZapInbox` and
    FastAPI ``dependency_overrides``).

    Attributes:
        status (AcceptedResponseStatus | None): Status returned on accepted
            sends in persistent mode. Setting ``status=None`` or
            ``persistent=False`` simulates a gateway running without
            persistence (``id=None, status=None, deduped=False``).
        persistent (bool): Whether sends generate sequential outbox ids and
            deduplicate by ``idempotency_key``.
        id_prefix (str): Prefix for generated outbox ids (default ``"out-"``).
        media (dict[str, bytes]): Map from WhatsApp ``message_id`` to raw
            media bytes returned by :meth:`get_message_media`.
        sent (list[ZapSentText]): Accepted (non-deduplicated) text sends, in
            order.
        calls (list[str]): Method names invoked on this fake, in order.
    """

    def __init__(
        self,
        *,
        status: AcceptedResponseStatus | None = AcceptedResponseStatus.QUEUED,
        persistent: bool = True,
        media: Mapping[str, bytes] | None = None,
        id_prefix: str = "out-",
    ) -> None:
        """Build a fake zap-api client with no network transport.

        Args:
            status (AcceptedResponseStatus | None): Status returned by
                :meth:`send_text`. Defaults to
                :attr:`AcceptedResponseStatus.QUEUED`. Pass
                :attr:`AcceptedResponseStatus.FAILED` to simulate an already
                failed outbox row, or ``None`` for non-persistent mode.
            persistent (bool): When ``True`` (default) and ``status`` is not
                ``None``, assigns sequential ids and deduplicates repeated
                ``idempotency_key`` calls. When ``False``, answers
                ``id=None, status=None, deduped=False`` on every send.
            media (Mapping[str, bytes] | None): Initial mapping of
                ``message_id`` to raw media bytes for
                :meth:`get_message_media`.
            id_prefix (str): Prefix for generated outbox ids (for example
                ``"out-1"``, ``"out-2"``).
        """
        super().__init__()
        self.status: AcceptedResponseStatus | None = status if persistent else None
        self.persistent: bool = persistent and status is not None
        self.id_prefix: str = id_prefix
        self.media: dict[str, bytes] = dict(media) if media is not None else {}
        self.sent: list[ZapSentText] = []
        self._by_key: dict[str, AcceptedResponse] = {}
        self._counter: int = 0

    def set_media(self, message_id: str, data: bytes) -> None:
        """Seed or replace media bytes returned by :meth:`get_message_media`.

        Args:
            message_id (str): The WhatsApp message id.
            data (bytes): Raw media bytes to serve for ``message_id``.
        """
        self.media[message_id] = data

    def sent_to(self, to: str) -> list[ZapSentText]:
        """Return every accepted text sent to one recipient.

        Args:
            to (str): Recipient phone digits (``chat_key``).

        Returns:
            list[ZapSentText]: Matching sent records, in send order.
        """
        return [item for item in self.sent if item.to == to]

    async def send_text(
        self,
        *,
        body: SendTextRequest | None = None,
        idempotency_key: str | None = None,
    ) -> AcceptedResponse:
        """Record a text send and return an :class:`AcceptedResponse`.

        In persistent mode (``persistent=True`` and ``status is not None``),
        repeating a previously seen ``idempotency_key`` returns the original
        ``id`` and ``status`` with ``deduped=True`` and does not append to
        :attr:`sent`. In non-persistent mode, every send returns
        ``id=None, status=None, deduped=False``.

        Args:
            body (SendTextRequest | None): The text request payload.
            idempotency_key (str | None): Optional idempotency key used to
                deduplicate retries.

        Returns:
            AcceptedResponse: The simulated ``202`` response.

        Raises:
            ValueError: When ``body`` is ``None``.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("send_text")
        if body is None:
            raise ValueError("body is required")
        if self.persistent and self.status is not None:
            if idempotency_key is not None and idempotency_key in self._by_key:
                original: AcceptedResponse = self._by_key[idempotency_key]
                return AcceptedResponse(
                    id=original.id,
                    status=original.status,
                    deduped=True,
                )
            self._counter += 1
            outbound_id: str | None = f"{self.id_prefix}{self._counter}"
            sent_status: AcceptedResponseStatus | None = self.status
            response: AcceptedResponse = AcceptedResponse(
                id=outbound_id,
                status=sent_status,
                deduped=False,
            )
            if idempotency_key is not None:
                self._by_key[idempotency_key] = response
        else:
            outbound_id = None
            sent_status = None
            response = AcceptedResponse(id=None, status=None, deduped=False)
        self.sent.append(
            ZapSentText(
                body=body,
                to=body.to,
                text=body.text,
                reply_to=body.reply_to,
                idempotency_key=idempotency_key,
                outbound_id=outbound_id,
                status=sent_status,
            )
        )
        return response

    async def get_message_media(
        self,
        message_id: str,
    ) -> bytes:
        """Return seeded media bytes for ``message_id`` or raise ``404``.

        Args:
            message_id (str): The WhatsApp message id (``messageId`` in the
                inbound webhook).

        Returns:
            bytes: The raw bytes stored under ``message_id`` in :attr:`media`.

        Raises:
            ValueError: If ``message_id`` is empty, ``.`` or ``..``, matching
                :meth:`ZapClient.get_message_media`.
            httpx.HTTPStatusError: A ``404`` error when ``message_id`` is not
                in :attr:`media`.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("get_message_media")
        if message_id in {"", ".", ".."}:
            raise ValueError(f"invalid path segment: {message_id!r}")
        data: bytes | None = self.media.get(message_id)
        if data is None:
            request: httpx.Request = httpx.Request(
                "GET", f"http://zap.fake/message/{message_id}/media"
            )
            response: httpx.Response = httpx.Response(
                404, json={"error": "not found"}, request=request
            )
            raise httpx.HTTPStatusError(
                f"FakeZapClient has no media for {message_id!r}; "
                "seed it with media={...} or set_media()",
                request=request,
                response=response,
            )
        return data


def sign_zap_webhook(body: bytes, secret: str | bytes) -> str:
    """Compute the ``x-zap-signature`` header value for a raw webhook body.

    Uses HMAC-SHA256 hex prefixed with :data:`ZAP_WEBHOOK_SIGNATURE_PREFIX`
    (``"sha256="``), matching the gateway's ``signPayload`` and accepted by
    :func:`~tempest_fastapi_sdk.integrations.messaging.zap.webhook_verifier`
    and
    :func:`~tempest_fastapi_sdk.integrations.messaging.zap.make_zap_webhook_dependency`.

    Args:
        body (bytes): Exact raw request bytes to sign.
        secret (str | bytes): Shared webhook secret. Strings are encoded as
            UTF-8.

    Returns:
        str: Signature string in the form ``"sha256=<hex>"``.

    Raises:
        ValueError: When ``secret`` is empty or whitespace only.
    """
    key: bytes = secret.encode("utf-8") if isinstance(secret, str) else secret
    if not key.strip():
        raise ValueError("webhook signing secret must not be empty")
    digest: str = hmac.new(key, body, hashlib.sha256).hexdigest()
    return f"{ZAP_WEBHOOK_SIGNATURE_PREFIX}{digest}"


def make_zap_inbound(
    *,
    message_id: str = "msg-1",
    from_: str = _DEFAULT_JID,
    chat_key: str | None = _DEFAULT_PHONE,
    push_name: str | None = "Fulano",
    text: str | None = "Hello!",
    media_type: ZapInboundMediaTypeEnum | None = None,
    media_url: str | None = None,
    timestamp: datetime | None = None,
    event: ZapWebhookEventEnum = ZapWebhookEventEnum.MESSAGE_RECEIVED,
) -> ZapInboundMessage:
    """Build a valid :class:`ZapInboundMessage` with sensible defaults.

    All fields are explicit typed keyword arguments so callers override only
    what a test cares about and get full static type checking. Serialize with
    ``model_dump_json(by_alias=True).encode("utf-8")`` to produce the wire
    payload for :func:`sign_zap_webhook`.

    Args:
        message_id (str): WhatsApp ``messageId``.
        from_ (str): Raw sender JID (``from`` on the wire).
        chat_key (str | None): Resolved recipient phone digits, or ``None``
            for groups, broadcasts, channels or unmapped LIDs.
        push_name (str | None): Sender display name.
        text (str | None): Text message body or media caption.
        media_type (ZapInboundMediaTypeEnum | None): Media category, or
            ``None`` for plain text.
        media_url (str | None): Gateway media path/URL, or ``None`` when
            absent or lost.
        timestamp (datetime | None): Message timestamp. Defaults to a fixed
            UTC timestamp for deterministic tests.
        event (ZapWebhookEventEnum): Webhook event name. Defaults to
            :attr:`ZapWebhookEventEnum.MESSAGE_RECEIVED`.

    Returns:
        ZapInboundMessage: Validated inbound message schema.
    """
    return ZapInboundMessage(
        event=event,
        message_id=message_id,
        from_=from_,
        chat_key=chat_key,
        push_name=push_name,
        text=text,
        media_type=media_type,
        media_url=media_url,
        timestamp=_DEFAULT_TIMESTAMP if timestamp is None else timestamp,
    )


def make_zap_status(
    *,
    id: str = "out-1",
    status: AcceptedResponseStatus = AcceptedResponseStatus.DELIVERED,
    consumer: str = "test-consumer",
    to: str = _DEFAULT_PHONE,
    kind: ZapOutboundKindEnum | str = ZapOutboundKindEnum.TEXT,
    wa_message_id: str | None = None,
    error: str | None = None,
    timestamp: datetime | None = None,
    event: ZapWebhookEventEnum | None = None,
) -> ZapStatusCallback:
    """Build a valid :class:`ZapStatusCallback` with sensible defaults.

    When ``event`` is omitted, derives ``message.<status>`` from ``status``
    (for ``sent``, ``delivered``, ``read`` and ``failed``). Serialize with
    ``model_dump_json(by_alias=True).encode("utf-8")`` to produce the wire
    payload for :func:`sign_zap_webhook`.

    Args:
        id (str): Outbox row id returned by the send's ``202``.
        status (AcceptedResponseStatus): Reported delivery status. Defaults to
            :attr:`AcceptedResponseStatus.DELIVERED`.
        consumer (str): Consumer name registered on the gateway.
        to (str): Recipient phone digits.
        kind (ZapOutboundKindEnum | str): Outbound message kind. Defaults to
            :attr:`ZapOutboundKindEnum.TEXT`.
        wa_message_id (str | None): WhatsApp message id, when known.
        error (str | None): Failure reason, typically set when ``status`` is
            :attr:`AcceptedResponseStatus.FAILED`.
        timestamp (datetime | None): Callback timestamp. Defaults to a fixed
            UTC timestamp for deterministic tests.
        event (ZapWebhookEventEnum | None): Explicit webhook event override.
            Derived from ``status`` when ``None``.

    Returns:
        ZapStatusCallback: Validated status callback schema.

    Raises:
        ValueError: When ``event`` is ``None`` and ``status`` is not a
            callback status (``queued`` or ``sending``).
    """
    resolved_event: ZapWebhookEventEnum | None = (
        _STATUS_EVENT_MAP.get(status) if event is None else event
    )
    if resolved_event is None:
        raise ValueError(
            f"status {status.value!r} has no webhook event; pass one of "
            "sent, delivered, read, failed or specify `event` explicitly"
        )
    kind_value: str = kind.value if isinstance(kind, ZapOutboundKindEnum) else kind
    return ZapStatusCallback(
        event=resolved_event,
        id=id,
        consumer=consumer,
        to=to,
        kind=kind_value,
        status=status,
        wa_message_id=wa_message_id,
        error=error,
        timestamp=_DEFAULT_TIMESTAMP if timestamp is None else timestamp,
    )


__all__: list[str] = [
    "FakeZapClient",
    "ZapSentText",
    "make_zap_inbound",
    "make_zap_status",
    "sign_zap_webhook",
]
