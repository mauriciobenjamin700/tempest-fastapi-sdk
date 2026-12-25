"""Models for the RevenueCat webhook body and the v1 customer info.

Re-exported from :mod:`tempest_integrations.subscriptions.revenuecat.schemas`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatCustomerInfo as RevenueCatCustomerInfo,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatEntitlement as RevenueCatEntitlement,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatEvent as RevenueCatEvent,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatExperiment as RevenueCatExperiment,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatSubscriber as RevenueCatSubscriber,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatSubscription as RevenueCatSubscription,
)
from tempest_integrations.subscriptions.revenuecat.schemas import (
    RevenueCatWebhook as RevenueCatWebhook,
)

__all__: list[str] = [
    "RevenueCatCustomerInfo",
    "RevenueCatEntitlement",
    "RevenueCatEvent",
    "RevenueCatExperiment",
    "RevenueCatSubscriber",
    "RevenueCatSubscription",
    "RevenueCatWebhook",
]
