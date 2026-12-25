"""In-memory stand-in for the Apify REST API v2 async client.

Re-exported from :mod:`tempest_integrations.testing.apify`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.testing.apify import ApifyActorCall as ApifyActorCall
from tempest_integrations.testing.apify import FakeApifyClient as FakeApifyClient

__all__: list[str] = [
    "ApifyActorCall",
    "FakeApifyClient",
]
