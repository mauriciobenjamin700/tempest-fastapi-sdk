"""Where Mercado Pago lives, and what tells production from test.

Re-exported from :mod:`tempest_integrations.payment.mercado_pago.environment`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.mercado_pago.environment import (
    DEFAULT_BASE_URL as DEFAULT_BASE_URL,
)

__all__: list[str] = [
    "DEFAULT_BASE_URL",
]
