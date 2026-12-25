"""The signed notification Mercado Pago sends about an order.

Re-exported from :mod:`tempest_integrations.testing.mercado_pago.delivery`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.mercado_pago.delivery import (
    FAKE_APPLICATION_ID as FAKE_APPLICATION_ID,
)
from tempest_integrations.testing.mercado_pago.delivery import (
    FAKE_USER_ID as FAKE_USER_ID,
)
from tempest_integrations.testing.mercado_pago.delivery import (
    FAKE_WEBHOOK_SECRET as FAKE_WEBHOOK_SECRET,
)
from tempest_integrations.testing.mercado_pago.delivery import (
    MercadoPagoDelivery as MercadoPagoDelivery,
)
from tempest_integrations.testing.mercado_pago.delivery import (
    build_mercado_pago_delivery as build_mercado_pago_delivery,
)
from tempest_integrations.testing.mercado_pago.delivery import (
    order_action as order_action,
)

__all__: list[str] = [
    "FAKE_APPLICATION_ID",
    "FAKE_USER_ID",
    "FAKE_WEBHOOK_SECRET",
    "MercadoPagoDelivery",
    "build_mercado_pago_delivery",
    "order_action",
]
