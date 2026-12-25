"""Stand-in for the RevenueCat REST client.

Re-exported from :mod:`tempest_integrations.testing.subscriptions`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.subscriptions import (
    FakeRevenueCatClient as FakeRevenueCatClient,
)

__all__: list[str] = [
    "FakeRevenueCatClient",
]
