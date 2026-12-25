"""The closed vocabularies of a RevenueCat webhook, as enums.

Re-exported from :mod:`tempest_integrations.subscriptions.revenuecat.events`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.subscriptions.revenuecat.events import (
    RevenueCatEnvironmentEnum as RevenueCatEnvironmentEnum,
)
from tempest_integrations.subscriptions.revenuecat.events import (
    RevenueCatEventTypeEnum as RevenueCatEventTypeEnum,
)
from tempest_integrations.subscriptions.revenuecat.events import (
    RevenueCatPeriodTypeEnum as RevenueCatPeriodTypeEnum,
)
from tempest_integrations.subscriptions.revenuecat.events import (
    RevenueCatReasonEnum as RevenueCatReasonEnum,
)
from tempest_integrations.subscriptions.revenuecat.events import (
    RevenueCatStoreEnum as RevenueCatStoreEnum,
)

__all__: list[str] = [
    "RevenueCatEnvironmentEnum",
    "RevenueCatEventTypeEnum",
    "RevenueCatPeriodTypeEnum",
    "RevenueCatReasonEnum",
    "RevenueCatStoreEnum",
]
