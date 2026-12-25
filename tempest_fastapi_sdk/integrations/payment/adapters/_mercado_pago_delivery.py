"""The FastAPI edge of the Mercado Pago adapter: the webhook delivery dependency.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.adapters.mercado_pago`,
which resolves the name on first access: a service that only charges imports
the adapter without FastAPI (#1233).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from fastapi import Depends
from tempest_integrations.payment.adapters._mercado_pago_client import (
    MercadoPagoOrderDelivery,
)
from tempest_integrations.payment.adapters.mercado_pago import (
    MercadoPagoCardProvider,
    MercadoPagoPixProvider,
)
from tempest_integrations.payment.mercado_pago.webhooks import (
    DEFAULT_SIGNATURE_VERSIONS,
    DEFAULT_TOLERANCE_SECONDS,
    MercadoPagoWebhookEvent,
)

from tempest_fastapi_sdk.integrations.payment.mercado_pago.webhooks import (
    make_mercado_pago_webhook_dependency,
)


def make_mercado_pago_webhook_delivery_dependency(
    secret: str,
    client: MercadoPagoPixProvider | MercadoPagoCardProvider,
    *,
    tolerance_seconds: float | None = DEFAULT_TOLERANCE_SECONDS,
    versions: Sequence[str] = DEFAULT_SIGNATURE_VERSIONS,
) -> Callable[..., Awaitable[MercadoPagoOrderDelivery]]:
    """Build a FastAPI dependency yielding a verified, re-read delivery.

    Args:
        secret (str): The webhook secret from the Mercado Pago dashboard. An
            empty secret rejects every delivery.
        client (MercadoPagoPixProvider | MercadoPagoCardProvider): Either
            adapter; used to re-read the order.
        tolerance_seconds (float | None): Maximum drift between the
            signature's ``ts`` and the clock. Defaults to
            :data:`DEFAULT_TOLERANCE_SECONDS`; ``None`` skips the check.
        versions (Sequence[str]): Hash versions to accept, in preference
            order.

    Returns:
        Callable[..., Awaitable[MercadoPagoOrderDelivery]]: The
        dependency. It refuses an unsigned or badly signed delivery with 401
        before the route runs, and re-reads the order by the signed
        ``data.id``.
    """
    verified = make_mercado_pago_webhook_dependency(
        secret,
        tolerance_seconds=tolerance_seconds,
        versions=versions,
    )

    async def dependency(
        notification: MercadoPagoWebhookEvent = Depends(verified),
    ) -> MercadoPagoOrderDelivery:
        """Re-read the order behind a verified notification.

        Args:
            notification (MercadoPagoWebhookEvent): The verified notification.

        Returns:
            MercadoPagoOrderDelivery: The delivery the adapters read.
        """
        return await client.read_delivery(notification)

    return dependency


__all__: list[str] = ["make_mercado_pago_webhook_delivery_dependency"]
