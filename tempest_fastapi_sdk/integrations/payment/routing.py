"""Run two Pix providers side by side while moving from one to the other.

Re-exported from :mod:`tempest_integrations.payment.routing`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.payment.routing import BUCKETS as BUCKETS
from tempest_integrations.payment.routing import PixProviderRouter as PixProviderRouter

__all__: list[str] = [
    "BUCKETS",
    "PixProviderRouter",
]
