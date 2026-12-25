"""Notification topics Mercado Pago sends to a ``notification_url``.

Re-exported from :mod:`tempest_integrations.payment.mercado_pago.events`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.mercado_pago.events import (
    MercadoPagoEventEnum as MercadoPagoEventEnum,
)

__all__: list[str] = [
    "MercadoPagoEventEnum",
]
