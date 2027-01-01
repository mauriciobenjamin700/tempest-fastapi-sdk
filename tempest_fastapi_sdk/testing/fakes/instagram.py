"""Stand-in for the Instagram publishing client.

Re-exported from :mod:`tempest_integrations.testing.instagram`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.instagram import (
    FakeInstagramClient as FakeInstagramClient,
)
from tempest_integrations.testing.instagram import (
    PublishedInstagramMedia as PublishedInstagramMedia,
)

__all__: list[str] = [
    "FakeInstagramClient",
    "PublishedInstagramMedia",
]
