"""Scraping providers -- external actor and extraction APIs.

Available:

- **`apify`** -- async :class:`ApifyClient` for synchronous Apify REST API v2
  actor runs plus :class:`InstagramApifyScraper` and pure Instagram handle/URL
  helpers.

.. code-block:: python

    from tempest_fastapi_sdk.integrations.scraping.apify import (
        ApifyClient,
        InstagramApifyScraper,
        apify_http_client,
    )
"""

from tempest_fastapi_sdk.integrations.scraping import apify as apify
from tempest_fastapi_sdk.integrations.scraping.apify import (
    APIFY_BASE_URL as APIFY_BASE_URL,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    DEFAULT_INSTAGRAM_POST_ACTOR_ID as DEFAULT_INSTAGRAM_POST_ACTOR_ID,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID as DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    INSTAGRAM_RESERVED_PATHS as INSTAGRAM_RESERVED_PATHS,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    ApifyClient as ApifyClient,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    ApifyClientProtocol as ApifyClientProtocol,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    InstagramApifyScraper as InstagramApifyScraper,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    InstagramPostSchema as InstagramPostSchema,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    InstagramProfileSchema as InstagramProfileSchema,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    apify_http_client as apify_http_client,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    extract_instagram_username as extract_instagram_username,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    instagram_profile_url as instagram_profile_url,
)
from tempest_fastapi_sdk.integrations.scraping.apify import (
    normalize_actor_id as normalize_actor_id,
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
    "apify",
    "apify_http_client",
    "extract_instagram_username",
    "instagram_profile_url",
    "normalize_actor_id",
]
