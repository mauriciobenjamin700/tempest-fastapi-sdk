"""Verify a Stripe webhook and hand the route a typed event.

Re-exported from :mod:`tempest_integrations.payment.stripe.webhooks`
(``tempest-integrations``): every name below is the object defined there,
except :func:`make_stripe_webhook_dependency`, which builds on FastAPI.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import Request
from tempest_integrations.payment.stripe.webhooks import (
    DEFAULT_TOLERANCE_SECONDS as DEFAULT_TOLERANCE_SECONDS,
)
from tempest_integrations.payment.stripe.webhooks import (
    STRIPE_SIGNATURE_HEADER as STRIPE_SIGNATURE_HEADER,
)
from tempest_integrations.payment.stripe.webhooks import (
    StripeWebhookEvent as StripeWebhookEvent,
)
from tempest_integrations.payment.stripe.webhooks import parse_event as parse_event
from tempest_integrations.payment.stripe.webhooks import (
    parse_signature_header as parse_signature_header,
)
from tempest_integrations.payment.stripe.webhooks import sign_payload as sign_payload
from tempest_integrations.payment.stripe.webhooks import (
    verify_signature as verify_signature,
)

from tempest_fastapi_sdk.exceptions import UnauthorizedException


def make_stripe_webhook_dependency(
    secret: str,
    *,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    error_message: str = "Invalid Stripe webhook signature",
) -> Callable[..., Awaitable[StripeWebhookEvent]]:
    """Build a FastAPI dependency yielding a verified, parsed event.

    Args:
        secret (str): The endpoint signing secret (``whsec_...``). It is
            **per endpoint**, not per account: a service with a test and a
            live endpoint has two.
        tolerance_seconds (int): Replay window, in seconds.
        error_message (str): Message on the raised
            :class:`UnauthorizedException`.

    Returns:
        Callable[..., Awaitable[StripeWebhookEvent]]: An async
        dependency returning a :class:`StripeWebhookEvent`.

    Raises:
        ValueError: When ``secret`` is empty or only whitespace, so an unset
            ``STRIPE_WEBHOOK_SECRET`` fails at boot instead of serving an
            endpoint that verifies against an empty key.
        UnauthorizedException: Raised by the returned dependency when the
            header is missing, malformed, outside the tolerance window, or
            signed with another secret.

    An **unknown event type** does not fail the request: Stripe adds event
    types continuously, and a service that 500s on one it has never seen
    turns their release into its own outage. The type is kept as
    ``event_type`` with ``event`` left ``None``.
    """
    if not secret.strip():
        raise ValueError("a non-empty Stripe webhook signing secret is required")

    async def dependency(request: Request) -> StripeWebhookEvent:
        """Verify and parse the inbound delivery.

        Args:
            request (Request): The inbound request.

        Returns:
            StripeWebhookEvent: The verified, decoded event.

        Raises:
            UnauthorizedException: If the signature is absent or invalid.
        """
        body = await request.body()
        header = request.headers.get(STRIPE_SIGNATURE_HEADER, "")
        if not header or not verify_signature(
            body, header, secret, tolerance_seconds=tolerance_seconds
        ):
            raise UnauthorizedException(error_message)
        return parse_event(body)

    return dependency


__all__: list[str] = [
    "DEFAULT_TOLERANCE_SECONDS",
    "STRIPE_SIGNATURE_HEADER",
    "StripeWebhookEvent",
    "make_stripe_webhook_dependency",
    "parse_event",
    "parse_signature_header",
    "sign_payload",
    "verify_signature",
]
