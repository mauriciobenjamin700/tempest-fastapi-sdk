"""In-memory stand-in for :class:`GmapsScraperClient` with zero network I/O.

Re-exported from :mod:`tempest_integrations.testing.gmaps_scraper`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.gmaps_scraper import (
    FakeGmapsScraperClient as FakeGmapsScraperClient,
)

__all__: list[str] = [
    "FakeGmapsScraperClient",
]
