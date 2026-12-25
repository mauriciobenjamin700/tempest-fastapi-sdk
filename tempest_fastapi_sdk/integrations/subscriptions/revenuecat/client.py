"""A minimal RevenueCat REST v1 client, for reconciliation.

Re-exported from :mod:`tempest_integrations.subscriptions.revenuecat.client`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.subscriptions.revenuecat.client import (
    REVENUECAT_API_BASE_URL as REVENUECAT_API_BASE_URL,
)
from tempest_integrations.subscriptions.revenuecat.client import (
    RevenueCatClient as RevenueCatClient,
)
from tempest_integrations.subscriptions.revenuecat.client import (
    revenuecat_http_client as revenuecat_http_client,
)

__all__: list[str] = [
    "REVENUECAT_API_BASE_URL",
    "RevenueCatClient",
    "revenuecat_http_client",
]
