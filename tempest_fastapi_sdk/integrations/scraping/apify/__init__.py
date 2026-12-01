"""Apify REST API v2 async client and Instagram scraping helpers.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.scraping.apify import (
        ApifyClient,
        InstagramApifyScraper,
        apify_http_client,
    )

    client = ApifyClient(apify_http_client("apify_api_..."))
    scraper = InstagramApifyScraper(client)
"""

from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    APIFY_BASE_URL as APIFY_BASE_URL,
)
from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    ApifyClient as ApifyClient,
)
from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    ApifyClientProtocol as ApifyClientProtocol,
)
from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    apify_http_client as apify_http_client,
)
from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    normalize_actor_id as normalize_actor_id,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    DEFAULT_INSTAGRAM_POST_ACTOR_ID as DEFAULT_INSTAGRAM_POST_ACTOR_ID,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID as DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    INSTAGRAM_RESERVED_PATHS as INSTAGRAM_RESERVED_PATHS,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    InstagramApifyScraper as InstagramApifyScraper,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    InstagramPostSchema as InstagramPostSchema,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    InstagramProfileSchema as InstagramProfileSchema,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    extract_instagram_username as extract_instagram_username,
)
from tempest_fastapi_sdk.integrations.scraping.apify.instagram import (
    instagram_profile_url as instagram_profile_url,
)

__all__: list[str] = [
    "APIFY_BASE_URL",
    "DEFAULT_INSTAGRAM_POST_ACTOR_ID",
    "DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID",
    "INSTAGRAM_RESERVED_PATHS",
    "ApifyClient",
    "ApifyClientProtocol",
    "InstagramApifyScraper",
    "InstagramPostSchema",
    "InstagramProfileSchema",
    "apify_http_client",
    "extract_instagram_username",
    "instagram_profile_url",
    "normalize_actor_id",
]
