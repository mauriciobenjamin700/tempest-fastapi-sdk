"""Verify an OpenPix webhook and hand the route a typed event.

Re-exported from :mod:`tempest_integrations.payment.openpix.webhooks`
(``tempest-integrations``): every name below is the object defined there,
except :func:`make_openpix_webhook_dependency` and
:func:`webhook_verifier`, which build on FastAPI.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Request
from tempest_integrations.payment.openpix.webhooks import (
    OPENPIX_WEBHOOK_PUBLIC_KEY as OPENPIX_WEBHOOK_PUBLIC_KEY,
)
from tempest_integrations.payment.openpix.webhooks import (
    OPENPIX_WEBHOOK_SIGNATURE_HEADER as OPENPIX_WEBHOOK_SIGNATURE_HEADER,
)
from tempest_integrations.payment.openpix.webhooks import (
    OpenPixSignatureVerifier as OpenPixSignatureVerifier,
)
from tempest_integrations.payment.openpix.webhooks import (
    OpenPixWebhookEvent as OpenPixWebhookEvent,
)
from tempest_integrations.payment.openpix.webhooks import (
    decode_public_key as decode_public_key,
)
from tempest_integrations.payment.openpix.webhooks import parse_event as parse_event

from tempest_fastapi_sdk.api.webhooks import RSAWebhookSignatureVerifier
from tempest_fastapi_sdk.exceptions import UnauthorizedException


class _OpenPixVerifier(RSAWebhookSignatureVerifier, OpenPixSignatureVerifier):
    """The package's verifier with the SDK's ``dependency()`` on it."""


def webhook_verifier(
    *,
    public_key_pem: str | bytes = OPENPIX_WEBHOOK_PUBLIC_KEY,
    header_name: str = OPENPIX_WEBHOOK_SIGNATURE_HEADER,
) -> RSAWebhookSignatureVerifier:
    """Build a verifier configured for OpenPix.

    Args:
        public_key_pem (str | bytes): PEM-encoded public key. Overridable
            so a caller can pin a rotated key without waiting for an SDK
            release — the provider can change it at any time and a hard
            constant would strand every consumer.
        header_name (str): Header carrying the signature.

    Returns:
        RSAWebhookSignatureVerifier: A verifier over ``sha256`` — the
        algorithm OpenPix documents (``sha256WithRSAEncryption``). It is
        also an :class:`OpenPixSignatureVerifier`, so ``verify`` refuses a
        ``None`` header.

    This supplies constants rather than forwarding arguments: the key and
    the header name are the whole point, and they are what every consumer
    would otherwise copy out of a docs page by hand.
    """
    return _OpenPixVerifier(
        public_key_pem,
        algorithm="sha256",
        header_name=header_name,
    )


def make_openpix_webhook_dependency(
    *,
    verifier: RSAWebhookSignatureVerifier | None = None,
    error_message: str = "Invalid OpenPix webhook signature",
) -> Callable[..., Awaitable[OpenPixWebhookEvent]]:
    """Build a FastAPI dependency yielding a verified, parsed event.

    Args:
        verifier (RSAWebhookSignatureVerifier | None): Verifier to use.
            Defaults to :func:`webhook_verifier`. Inject one to pin a
            rotated key, or a verifier over a test key pair in tests.
        error_message (str): Message on the raised
            :class:`UnauthorizedException`.

    Returns:
        Callable[..., Awaitable[OpenPixWebhookEvent]]: An async
        dependency that verifies the signature, decodes the body and
        returns an :class:`OpenPixWebhookEvent`.

    Raises:
        UnauthorizedException: Raised by the returned dependency when the
            signature is missing or does not verify.

    Two behaviours are deliberate. An **unrecognized event name** does not
    fail the request: OpenPix adds events, and a service that 500s on one
    it has never seen turns a provider's release into its own outage — the
    name is kept as ``event_name`` with ``event`` left ``None``. A body
    that is **not JSON** is also not an error here; it verified, so it came
    from OpenPix, and rejecting it would discard a delivery the provider
    considers sent. ``payload`` stays empty and ``body`` carries the bytes.
    """
    active = verifier if verifier is not None else webhook_verifier()

    async def dependency(request: Request) -> OpenPixWebhookEvent:
        """Verify and parse the inbound delivery.

        Args:
            request (Request): The inbound request.

        Returns:
            OpenPixWebhookEvent: The verified, decoded event.

        Raises:
            UnauthorizedException: If the signature is absent or invalid.
        """
        body = await request.body()
        signature = request.headers.get(active.header_name)
        if not signature or not active.verify(body, signature):
            raise UnauthorizedException(error_message)
        return parse_event(body)

    return dependency


__all__: list[str] = [
    "OPENPIX_WEBHOOK_PUBLIC_KEY",
    "OPENPIX_WEBHOOK_SIGNATURE_HEADER",
    "OpenPixSignatureVerifier",
    "OpenPixWebhookEvent",
    "decode_public_key",
    "make_openpix_webhook_dependency",
    "parse_event",
    "webhook_verifier",
]
