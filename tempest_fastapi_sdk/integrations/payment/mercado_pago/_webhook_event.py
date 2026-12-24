"""The verified Mercado Pago delivery, without the web framework that verifies it.

Split out of :mod:`tempest_fastapi_sdk.integrations.payment.mercado_pago.webhooks`,
which re-exports it: that module declares a FastAPI dependency, and the
payment adapter reads the event without needing one (#1233).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tempest_fastapi_sdk.integrations.payment.mercado_pago.events import (
    MercadoPagoEventEnum,
)


@dataclass(frozen=True, slots=True)
class MercadoPagoWebhookEvent:
    """A verified Mercado Pago notification.

    A dataclass rather than a ``BaseSchema``: this is the value handed to a
    route, not a wire DTO. ``BaseSchema`` sets ``use_enum_values=True``,
    which would store :attr:`event` as a bare ``str`` — and then
    ``event.event is MercadoPagoEventEnum.PAYMENT`` would be silently ``False``
    on every delivery.

    Attributes:
        topic (str): The notification type exactly as delivered.
        event (MercadoPagoEventEnum | None): The parsed topic.
            :attr:`MercadoPagoEventEnum.UNKNOWN` when Mercado Pago sent one this
            SDK version does not name, ``None`` when the delivery carried no
            topic at all.
        data_id (str): The resource id the notification points at, read
            from the ``data.id`` query parameter — the value the signature
            covers. Kept as delivered, uppercase for an order
            (``ORD01...``), even though the signature covers it lowercased:
            it is what you re-read from the API before acting, and
            ``GET /v1/orders/{id}`` answers to the delivered spelling.
        payload (dict[str, Any]): The decoded body. **Not covered by the
            signature**: the manifest signs ``data.id``, ``x-request-id``
            and ``ts``, never the body.
        body (bytes): The raw body, byte-for-byte, for logging or a second
            verification.
    """

    topic: str
    event: MercadoPagoEventEnum | None = None
    data_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    body: bytes = b""


__all__: list[str] = ["MercadoPagoWebhookEvent"]
