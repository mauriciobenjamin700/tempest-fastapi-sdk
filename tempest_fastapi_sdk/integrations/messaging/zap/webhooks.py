"""Verify a zap-api webhook and hand the route a typed delivery.

Re-exported from :mod:`tempest_integrations.messaging.zap.webhooks`
(``tempest-integrations``): every name below is the object defined there,
except :func:`make_zap_webhook_dependency` and
:func:`webhook_verifier`, which build on FastAPI.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Request
from tempest_integrations.messaging.zap.webhooks import (
    ZAP_INBOUND_EVENT as ZAP_INBOUND_EVENT,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZAP_WEBHOOK_SIGNATURE_HEADER as ZAP_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZAP_WEBHOOK_SIGNATURE_PREFIX as ZAP_WEBHOOK_SIGNATURE_PREFIX,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapChatTypeEnum as ZapChatTypeEnum,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapInboundMediaTypeEnum as ZapInboundMediaTypeEnum,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapInboundMessage as ZapInboundMessage,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapJidServerEnum as ZapJidServerEnum,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapOutboundKindEnum as ZapOutboundKindEnum,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapSignatureVerifier as ZapSignatureVerifier,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapStatusCallback as ZapStatusCallback,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapWebhookDelivery as ZapWebhookDelivery,
)
from tempest_integrations.messaging.zap.webhooks import (
    ZapWebhookEventEnum as ZapWebhookEventEnum,
)
from tempest_integrations.messaging.zap.webhooks import (
    is_forward_transition as is_forward_transition,
)
from tempest_integrations.messaging.zap.webhooks import parse_delivery as parse_delivery
from tempest_integrations.messaging.zap.webhooks import (
    verify_signature as verify_signature,
)

from tempest_fastapi_sdk.api.webhooks import WebhookSignatureVerifier
from tempest_fastapi_sdk.exceptions import UnauthorizedException


class _ZapVerifier(WebhookSignatureVerifier, ZapSignatureVerifier):
    """The package's verifier with the SDK's ``dependency()`` on it."""


def webhook_verifier(secret: str | bytes) -> WebhookSignatureVerifier:
    """Build a verifier configured for zap-api.

    Args:
        secret (str | bytes): The secret registered with the consumer's
            webhook (``npm run webhook:set -- <consumer> <url> --secret
            <secret>`` on the gateway).

    Returns:
        WebhookSignatureVerifier: An HMAC-SHA256 verifier reading
        :data:`ZAP_WEBHOOK_SIGNATURE_HEADER`, hex-encoded, with the
        ``sha256=`` prefix stripped. The comparison is
        :func:`hmac.compare_digest`. It is also a
        :class:`ZapSignatureVerifier`, so ``verify`` refuses a ``None``
        header.
    """
    return _ZapVerifier(
        secret,
        algorithm="sha256",
        header_name=ZAP_WEBHOOK_SIGNATURE_HEADER,
        encoding="hex",
        prefix=ZAP_WEBHOOK_SIGNATURE_PREFIX,
    )


def make_zap_webhook_dependency(
    *,
    secret: str | bytes | None = None,
    verifier: WebhookSignatureVerifier | None = None,
    error_message: str = "Invalid zap-api webhook signature",
) -> Callable[..., Awaitable[ZapWebhookDelivery]]:
    """Build a FastAPI dependency yielding a verified, parsed delivery.

    Args:
        secret (str | bytes | None): The webhook secret. Builds the verifier
            with :func:`webhook_verifier`.
        verifier (WebhookSignatureVerifier | None): A verifier to use instead
            of ``secret`` — for a rotated secret checked by a custom
            verifier, or a test double.
        error_message (str): Message on the raised
            :class:`UnauthorizedException`.

    Returns:
        Callable[..., Awaitable[ZapWebhookDelivery]]: An async
        dependency that verifies the signature over the raw body, decodes
        it, and returns a :class:`ZapWebhookDelivery`.

    Raises:
        ValueError: If both ``secret`` and ``verifier`` are given, or
            neither is, or ``secret`` is empty. The gateway signs a delivery
            only when the webhook was registered with a secret — without
            one it POSTs **unsigned** — and this dependency refuses to be
            built in a shape that would accept that.
        UnauthorizedException: Raised by the returned dependency when the
            signature header is missing or does not verify.

    An **unrecognized event**, a body that does not match its event's model,
    and a body that is **not JSON** do not fail the request: the signature
    verified, so the gateway sent it, and a non-2xx only makes it retry the
    same bytes. Each comes back with ``event`` left ``None``.
    """
    if secret is not None and verifier is not None:
        raise ValueError("pass `secret` or `verifier`, not both")
    if verifier is not None:
        active: WebhookSignatureVerifier = verifier
    elif secret:
        active = webhook_verifier(secret)
    else:
        raise ValueError("a non-empty `secret` (or a `verifier`) is required")

    async def dependency(request: Request) -> ZapWebhookDelivery:
        """Verify and parse the inbound delivery.

        Args:
            request (Request): The inbound request.

        Returns:
            ZapWebhookDelivery: The verified, decoded delivery.

        Raises:
            UnauthorizedException: If the signature is absent or invalid.
        """
        body = await request.body()
        signature = request.headers.get(active.header_name)
        if (
            not signature
            or not signature.startswith(active.prefix)
            or not active.verify(body, signature)
        ):
            raise UnauthorizedException(error_message)
        return parse_delivery(body)

    return dependency


__all__: list[str] = [
    "ZAP_INBOUND_EVENT",
    "ZAP_WEBHOOK_SIGNATURE_HEADER",
    "ZAP_WEBHOOK_SIGNATURE_PREFIX",
    "ZapChatTypeEnum",
    "ZapInboundMediaTypeEnum",
    "ZapInboundMessage",
    "ZapJidServerEnum",
    "ZapOutboundKindEnum",
    "ZapSignatureVerifier",
    "ZapStatusCallback",
    "ZapWebhookDelivery",
    "ZapWebhookEventEnum",
    "is_forward_transition",
    "make_zap_webhook_dependency",
    "parse_delivery",
    "verify_signature",
    "webhook_verifier",
]
