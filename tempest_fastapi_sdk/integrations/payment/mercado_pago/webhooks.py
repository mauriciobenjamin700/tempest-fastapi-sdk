"""Verify that a notification really came from Mercado Pago.

Re-exported from :mod:`tempest_integrations.payment.mercado_pago.webhooks`
(``tempest-integrations``): every name below is the object defined there,
except :func:`make_mercado_pago_webhook_dependency`, which builds on FastAPI.
The rules of the signature, and where each was measured, are documented there.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from fastapi import Request
from tempest_integrations.payment.mercado_pago.webhooks import (
    DEFAULT_SIGNATURE_VERSIONS as DEFAULT_SIGNATURE_VERSIONS,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    DEFAULT_TOLERANCE_SECONDS as DEFAULT_TOLERANCE_SECONDS,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    MERCADO_PAGO_DATA_ID_QUERY as MERCADO_PAGO_DATA_ID_QUERY,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    MERCADO_PAGO_REQUEST_ID_HEADER as MERCADO_PAGO_REQUEST_ID_HEADER,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    MERCADO_PAGO_SIGNATURE_HEADER as MERCADO_PAGO_SIGNATURE_HEADER,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    MercadoPagoWebhookEvent as MercadoPagoWebhookEvent,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    SignatureHeader as SignatureHeader,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    build_manifest as build_manifest,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    parse_event as parse_event,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    parse_signature_header as parse_signature_header,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    sign_manifest as sign_manifest,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    verify_signature as verify_signature,
)

from tempest_fastapi_sdk.exceptions import UnauthorizedException


def make_mercado_pago_webhook_dependency(
    secret: str,
    *,
    tolerance_seconds: float | None = DEFAULT_TOLERANCE_SECONDS,
    versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
    error_message: str = "Invalid Mercado Pago webhook signature",
) -> Callable[..., Awaitable[MercadoPagoWebhookEvent]]:
    """Build a FastAPI dependency yielding a verified notification.

    Args:
        secret (str): The webhook secret from the Mercado Pago dashboard.
            An empty or blank secret rejects every delivery, as
            :func:`verify_signature` does.
        tolerance_seconds (float | None): Maximum drift between ``ts`` and
            the clock, forwarded to :func:`verify_signature`. Defaults to
            :data:`DEFAULT_TOLERANCE_SECONDS`; ``None`` skips the check, as
            upstream does.
        versions (Sequence[str]): Hash versions to accept, in preference
            order. Defaults to :data:`DEFAULT_SIGNATURE_VERSIONS`.
        error_message (str): Message on the raised
            :class:`UnauthorizedException`.

    Returns:
        Callable[..., Awaitable[MercadoPagoWebhookEvent]]: An
        async dependency that reads ``data.id`` from the query string and
        ``x-signature`` / ``x-request-id`` from the headers, verifies them,
        and returns a :class:`MercadoPagoWebhookEvent`.

    Raises:
        UnauthorizedException: Raised by the returned dependency when
            ``x-signature`` is missing or the delivery does not verify —
            including a ``data.id`` or ``x-request-id`` absent from the
            request while the signature covered it. The route handler is
            never called.

    The signature covers ``data.id``, ``x-request-id`` and ``ts`` — **not
    the body**. ``data_id`` on the returned event is therefore the one
    value the provider vouched for; ``payload`` and ``topic`` came along
    unsigned. Re-read the resource from the API by ``data_id`` before
    acting on it.

    A body that is **not JSON** does not fail the request: the delivery
    verified, and rejecting it would discard a notification the provider
    considers sent. ``payload`` stays empty and ``body`` carries the bytes.
    The topic is read from the body's ``type``, falling back to the
    ``type`` query parameter Mercado Pago also appends; a topic this SDK
    version does not name becomes :attr:`MercadoPagoEventEnum.UNKNOWN` rather
    than an error, so a provider release does not become an outage here.
    """

    async def dependency(request: Request) -> MercadoPagoWebhookEvent:
        """Verify and parse the inbound notification.

        Args:
            request (Request): The inbound request.

        Returns:
            MercadoPagoWebhookEvent: The verified, decoded notification.

        Raises:
            UnauthorizedException: If the signature is absent or invalid.
        """
        signature = request.headers.get(MERCADO_PAGO_SIGNATURE_HEADER, "")
        data_id = request.query_params.get(MERCADO_PAGO_DATA_ID_QUERY)
        request_id = request.headers.get(MERCADO_PAGO_REQUEST_ID_HEADER, "")
        if not signature or not verify_signature(
            secret=secret,
            signature_header=signature,
            data_id=data_id,
            request_id=request_id,
            versions=versions,
            tolerance_seconds=tolerance_seconds,
        ):
            raise UnauthorizedException(error_message)

        return parse_event(
            await request.body(),
            data_id=data_id,
            query_type=request.query_params.get("type"),
        )

    return dependency


__all__: list[str] = [
    "DEFAULT_SIGNATURE_VERSIONS",
    "DEFAULT_TOLERANCE_SECONDS",
    "MERCADO_PAGO_DATA_ID_QUERY",
    "MERCADO_PAGO_REQUEST_ID_HEADER",
    "MERCADO_PAGO_SIGNATURE_HEADER",
    "MercadoPagoWebhookEvent",
    "SignatureHeader",
    "build_manifest",
    "make_mercado_pago_webhook_dependency",
    "parse_event",
    "parse_signature_header",
    "sign_manifest",
    "verify_signature",
]
