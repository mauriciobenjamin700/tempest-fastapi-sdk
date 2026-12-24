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

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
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

_LAZY_ATTRIBUTES: dict[str, str] = {
    "APIFY_BASE_URL": f"{__name__}.apify",
    "ApifyClient": f"{__name__}.apify",
    "ApifyClientProtocol": f"{__name__}.apify",
    "DEFAULT_INSTAGRAM_POST_ACTOR_ID": f"{__name__}.apify",
    "DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID": f"{__name__}.apify",
    "INSTAGRAM_RESERVED_PATHS": f"{__name__}.apify",
    "InstagramApifyScraper": f"{__name__}.apify",
    "InstagramPostSchema": f"{__name__}.apify",
    "InstagramProfileSchema": f"{__name__}.apify",
    "apify_http_client": f"{__name__}.apify",
    "extract_instagram_username": f"{__name__}.apify",
    "instagram_profile_url": f"{__name__}.apify",
    "normalize_actor_id": f"{__name__}.apify",
}
"""Exported name → submodule that defines it, read by :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Load a re-exported name from its submodule on first access.

        Hidden from type checkers on purpose: a visible ``__getattr__``
        would make every unknown attribute type as ``Any`` instead of an
        error.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The re-exported object, or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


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
