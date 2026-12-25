"""Payment providers that charge nobody.

Re-exported from :mod:`tempest_integrations.testing.payment`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.payment import FakeCardProvider as FakeCardProvider
from tempest_integrations.testing.payment import (
    FakePayoutProvider as FakePayoutProvider,
)
from tempest_integrations.testing.payment import FakePixProvider as FakePixProvider

__all__: list[str] = [
    "FakeCardProvider",
    "FakePayoutProvider",
    "FakePixProvider",
]
