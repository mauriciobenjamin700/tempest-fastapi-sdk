"""Instagram OAuth and content publishing (photos, Reels, carousels, Stories).

Import everything needed for Instagram publishing from this package:

.. code-block:: python

    from tempest_fastapi_sdk.integrations.social.instagram import (
        InstagramClient,
        InstagramOAuthClient,
        instagram_http_client,
    )
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.integrations.social.instagram.client import (
    InstagramClient as InstagramClient,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_AUTH_URL as INSTAGRAM_AUTH_URL,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_BASE_URL as INSTAGRAM_BASE_URL,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_FACEBOOK_BASE_URL as INSTAGRAM_FACEBOOK_BASE_URL,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_GRAPH_VERSION as INSTAGRAM_GRAPH_VERSION,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_LONG_LIVED_TOKEN_PATH as INSTAGRAM_LONG_LIVED_TOKEN_PATH,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_PUBLISHING_SCOPES as INSTAGRAM_PUBLISHING_SCOPES,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_REFRESH_TOKEN_PATH as INSTAGRAM_REFRESH_TOKEN_PATH,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    INSTAGRAM_TOKEN_URL as INSTAGRAM_TOKEN_URL,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    instagram_http_client as instagram_http_client,
)
from tempest_fastapi_sdk.integrations.social.instagram.environment import (
    validate_instagram_graph_version as validate_instagram_graph_version,
)
from tempest_fastapi_sdk.integrations.social.instagram.oauth import (
    InstagramOAuthClient as InstagramOAuthClient,
)
from tempest_fastapi_sdk.integrations.social.instagram.publisher import (
    INSTAGRAM_MAX_POLL_INTERVAL as INSTAGRAM_MAX_POLL_INTERVAL,
)
from tempest_fastapi_sdk.integrations.social.instagram.publisher import (
    INSTAGRAM_POLL_INTERVAL as INSTAGRAM_POLL_INTERVAL,
)
from tempest_fastapi_sdk.integrations.social.instagram.publisher import (
    INSTAGRAM_PROCESSING_TIMEOUT as INSTAGRAM_PROCESSING_TIMEOUT,
)
from tempest_fastapi_sdk.integrations.social.instagram.publisher import (
    InstagramPublisher as InstagramPublisher,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    INSTAGRAM_ALT_TEXT_MAX_LENGTH as INSTAGRAM_ALT_TEXT_MAX_LENGTH,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    INSTAGRAM_CAPTION_MAX_LENGTH as INSTAGRAM_CAPTION_MAX_LENGTH,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    INSTAGRAM_CAROUSEL_MAX_ITEMS as INSTAGRAM_CAROUSEL_MAX_ITEMS,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    INSTAGRAM_CAROUSEL_MIN_ITEMS as INSTAGRAM_CAROUSEL_MIN_ITEMS,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramCarouselItemSchema as InstagramCarouselItemSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramContainerCreateSchema as InstagramContainerCreateSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramContainerStatusEnum as InstagramContainerStatusEnum,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramContainerStatusSchema as InstagramContainerStatusSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramMediaTypeEnum as InstagramMediaTypeEnum,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramProfileSchema as InstagramProfileSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramPublishingLimitSchema as InstagramPublishingLimitSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramPublishResultSchema as InstagramPublishResultSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramShortLivedTokenSchema as InstagramShortLivedTokenSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    InstagramTokenSchema as InstagramTokenSchema,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    validate_instagram_id as validate_instagram_id,
)
from tempest_fastapi_sdk.integrations.social.instagram.schemas import (
    validate_public_media_url as validate_public_media_url,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.exceptions.integration import (
        InstagramApiException as InstagramApiException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        InstagramForbiddenException as InstagramForbiddenException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        InstagramMediaProcessingException as InstagramMediaProcessingException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        InstagramRateLimitException as InstagramRateLimitException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        InstagramUnauthorizedException as InstagramUnauthorizedException,
    )

_LAZY_EXCEPTION_NAMES: frozenset[str] = frozenset(
    {
        "InstagramApiException",
        "InstagramForbiddenException",
        "InstagramMediaProcessingException",
        "InstagramRateLimitException",
        "InstagramUnauthorizedException",
    }
)

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Resolve Instagram exception classes lazily to avoid eager FastAPI imports."""
        if name in _LAZY_EXCEPTION_NAMES:
            from importlib import import_module

            value = getattr(
                import_module("tempest_fastapi_sdk.exceptions.integration"), name
            )
            globals()[name] = value
            return value
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List exported names, lazy exception classes included."""
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "INSTAGRAM_ALT_TEXT_MAX_LENGTH",
    "INSTAGRAM_AUTH_URL",
    "INSTAGRAM_BASE_URL",
    "INSTAGRAM_CAPTION_MAX_LENGTH",
    "INSTAGRAM_CAROUSEL_MAX_ITEMS",
    "INSTAGRAM_CAROUSEL_MIN_ITEMS",
    "INSTAGRAM_FACEBOOK_BASE_URL",
    "INSTAGRAM_GRAPH_VERSION",
    "INSTAGRAM_LONG_LIVED_TOKEN_PATH",
    "INSTAGRAM_MAX_POLL_INTERVAL",
    "INSTAGRAM_POLL_INTERVAL",
    "INSTAGRAM_PROCESSING_TIMEOUT",
    "INSTAGRAM_PUBLISHING_SCOPES",
    "INSTAGRAM_REFRESH_TOKEN_PATH",
    "INSTAGRAM_TOKEN_URL",
    "InstagramApiException",
    "InstagramCarouselItemSchema",
    "InstagramClient",
    "InstagramContainerCreateSchema",
    "InstagramContainerStatusEnum",
    "InstagramContainerStatusSchema",
    "InstagramForbiddenException",
    "InstagramMediaProcessingException",
    "InstagramMediaTypeEnum",
    "InstagramOAuthClient",
    "InstagramProfileSchema",
    "InstagramPublishResultSchema",
    "InstagramPublisher",
    "InstagramPublishingLimitSchema",
    "InstagramRateLimitException",
    "InstagramShortLivedTokenSchema",
    "InstagramTokenSchema",
    "InstagramUnauthorizedException",
    "instagram_http_client",
    "validate_instagram_graph_version",
    "validate_instagram_id",
    "validate_public_media_url",
]
