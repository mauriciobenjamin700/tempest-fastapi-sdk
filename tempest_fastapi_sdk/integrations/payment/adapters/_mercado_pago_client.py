"""The Orders API client shared by the Mercado Pago Pix and card adapters.

Re-exported from :mod:`tempest_integrations.payment.adapters._mercado_pago_client`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.adapters._mercado_pago_client import (
    MercadoPagoOrderDelivery as MercadoPagoOrderDelivery,
)
from tempest_integrations.payment.adapters._mercado_pago_client import (
    _OrdersClient as _OrdersClient,
)

__all__: list[str] = [
    "MercadoPagoOrderDelivery",
]
