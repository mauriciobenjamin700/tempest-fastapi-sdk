"""Async REST API v2 client for Apify synchronous actor runs.

Re-exported from :mod:`tempest_integrations.scraping.apify.client`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.scraping.apify.client import APIFY_BASE_URL as APIFY_BASE_URL
from tempest_integrations.scraping.apify.client import ApifyClient as ApifyClient
from tempest_integrations.scraping.apify.client import (
    ApifyClientProtocol as ApifyClientProtocol,
)
from tempest_integrations.scraping.apify.client import (
    apify_http_client as apify_http_client,
)
from tempest_integrations.scraping.apify.client import (
    normalize_actor_id as normalize_actor_id,
)

__all__: list[str] = [
    "APIFY_BASE_URL",
    "ApifyClient",
    "ApifyClientProtocol",
    "apify_http_client",
    "normalize_actor_id",
]
