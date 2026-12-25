"""Instagram scraping adapter and pure username/URL helpers built on Apify.

Re-exported from :mod:`tempest_integrations.scraping.apify.instagram`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.scraping.apify.instagram import (
    DEFAULT_INSTAGRAM_POST_ACTOR_ID as DEFAULT_INSTAGRAM_POST_ACTOR_ID,
)
from tempest_integrations.scraping.apify.instagram import (
    DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID as DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
)
from tempest_integrations.scraping.apify.instagram import (
    INSTAGRAM_RESERVED_PATHS as INSTAGRAM_RESERVED_PATHS,
)
from tempest_integrations.scraping.apify.instagram import (
    InstagramApifyScraper as InstagramApifyScraper,
)
from tempest_integrations.scraping.apify.instagram import (
    InstagramPostSchema as InstagramPostSchema,
)
from tempest_integrations.scraping.apify.instagram import (
    InstagramProfileSchema as InstagramProfileSchema,
)
from tempest_integrations.scraping.apify.instagram import (
    extract_instagram_username as extract_instagram_username,
)
from tempest_integrations.scraping.apify.instagram import (
    instagram_profile_url as instagram_profile_url,
)

__all__: list[str] = [
    "DEFAULT_INSTAGRAM_POST_ACTOR_ID",
    "DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID",
    "INSTAGRAM_RESERVED_PATHS",
    "InstagramApifyScraper",
    "InstagramPostSchema",
    "InstagramProfileSchema",
    "extract_instagram_username",
    "instagram_profile_url",
]
