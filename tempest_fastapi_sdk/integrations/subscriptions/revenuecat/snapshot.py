"""Translate a RevenueCat event into one normalized subscription state.

Re-exported from :mod:`tempest_integrations.subscriptions.revenuecat.snapshot`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.subscriptions.revenuecat.snapshot import (
    SubscriptionSnapshot as SubscriptionSnapshot,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    SubscriptionStatusEnum as SubscriptionStatusEnum,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    normalize as normalize,
)

__all__: list[str] = [
    "SubscriptionSnapshot",
    "SubscriptionStatusEnum",
    "normalize",
]
