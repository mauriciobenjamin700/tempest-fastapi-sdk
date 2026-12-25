"""Reduce a RevenueCat event, or the customer it has now, to one state.

Re-exported from :mod:`tempest_integrations.subscriptions.revenuecat.snapshot`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.subscriptions.revenuecat.snapshot import (
    SubscriptionSnapshot as SubscriptionSnapshot,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    SubscriptionState as SubscriptionState,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    SubscriptionStatusEnum as SubscriptionStatusEnum,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    normalize as normalize,
)
from tempest_integrations.subscriptions.revenuecat.snapshot import (
    subscription_state as subscription_state,
)

__all__: list[str] = [
    "SubscriptionSnapshot",
    "SubscriptionState",
    "SubscriptionStatusEnum",
    "normalize",
    "subscription_state",
]
