"""The verified Mercado Pago delivery, without the web framework that verifies it.

Re-exported from :mod:`tempest_integrations.payment.mercado_pago._webhook_event`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.mercado_pago._webhook_event import (
    MercadoPagoWebhookEvent as MercadoPagoWebhookEvent,
)

__all__: list[str] = [
    "MercadoPagoWebhookEvent",
]
