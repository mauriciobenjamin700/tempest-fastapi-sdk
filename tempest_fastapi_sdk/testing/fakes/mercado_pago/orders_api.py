"""Mercado Pago's ``/v1/orders``, with state, as an ``httpx`` handler.

Re-exported from :mod:`tempest_integrations.testing.mercado_pago.orders_api`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.mercado_pago.orders_api import (
    DEFAULT_PIX_EXPIRATION as DEFAULT_PIX_EXPIRATION,
)
from tempest_integrations.testing.mercado_pago.orders_api import (
    TRANSITIONS as TRANSITIONS,
)
from tempest_integrations.testing.mercado_pago.orders_api import (
    FakeMercadoPagoOrdersAPI as FakeMercadoPagoOrdersAPI,
)
from tempest_integrations.testing.mercado_pago.orders_api import (
    FakeOrdersSnapshot as FakeOrdersSnapshot,
)

__all__: list[str] = [
    "DEFAULT_PIX_EXPIRATION",
    "TRANSITIONS",
    "FakeMercadoPagoOrdersAPI",
    "FakeOrdersSnapshot",
]
