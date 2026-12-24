"""LinkedIn OAuth 2.0 and versioned Posts / Images API integration.

Import everything needed for LinkedIn publishing from this package:

.. code-block:: python

    from tempest_fastapi_sdk.integrations.social.linkedin import (
        LINKEDIN_ORGANIZATION_SCOPES,
        LINKEDIN_PERSONAL_SCOPES,
        LinkedInClient,
        LinkedInOAuthClient,
        linkedin_http_client,
    )
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInApiException as LinkedInApiException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInForbiddenException as LinkedInForbiddenException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInRateLimitException as LinkedInRateLimitException,
    )
    from tempest_fastapi_sdk.exceptions.integration import (
        LinkedInUnauthorizedException as LinkedInUnauthorizedException,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.client import (
        LinkedInClient as LinkedInClient,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_API_VERSION as LINKEDIN_API_VERSION,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_AUTH_URL as LINKEDIN_AUTH_URL,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_BASE_URL as LINKEDIN_BASE_URL,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_ORGANIZATION_SCOPES as LINKEDIN_ORGANIZATION_SCOPES,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_PERSONAL_SCOPES as LINKEDIN_PERSONAL_SCOPES,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_RESTLI_ID_HEADER as LINKEDIN_RESTLI_ID_HEADER,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_RESTLI_PROTOCOL_HEADER as LINKEDIN_RESTLI_PROTOCOL_HEADER,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_RESTLI_PROTOCOL_VERSION as LINKEDIN_RESTLI_PROTOCOL_VERSION,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_TOKEN_URL as LINKEDIN_TOKEN_URL,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_USERINFO_PATH as LINKEDIN_USERINFO_PATH,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        LINKEDIN_VERSION_HEADER as LINKEDIN_VERSION_HEADER,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        linkedin_http_client as linkedin_http_client,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
        validate_linkedin_api_version as validate_linkedin_api_version,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.oauth import (
        LinkedInOAuthClient as LinkedInOAuthClient,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInArticleContentSchema as LinkedInArticleContentSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInFeedDistributionEnum as LinkedInFeedDistributionEnum,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInLifecycleStateEnum as LinkedInLifecycleStateEnum,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInMediaUploadSchema as LinkedInMediaUploadSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInPostCreateSchema as LinkedInPostCreateSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInPostResultSchema as LinkedInPostResultSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInTokenSchema as LinkedInTokenSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInUserInfoSchema as LinkedInUserInfoSchema,
    )
    from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
        LinkedInVisibilityEnum as LinkedInVisibilityEnum,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "LINKEDIN_API_VERSION": f"{__name__}.environment",
    "LINKEDIN_AUTH_URL": f"{__name__}.environment",
    "LINKEDIN_BASE_URL": f"{__name__}.environment",
    "LINKEDIN_ORGANIZATION_SCOPES": f"{__name__}.environment",
    "LINKEDIN_PERSONAL_SCOPES": f"{__name__}.environment",
    "LINKEDIN_RESTLI_ID_HEADER": f"{__name__}.environment",
    "LINKEDIN_RESTLI_PROTOCOL_HEADER": f"{__name__}.environment",
    "LINKEDIN_RESTLI_PROTOCOL_VERSION": f"{__name__}.environment",
    "LINKEDIN_TOKEN_URL": f"{__name__}.environment",
    "LINKEDIN_USERINFO_PATH": f"{__name__}.environment",
    "LINKEDIN_VERSION_HEADER": f"{__name__}.environment",
    "LinkedInApiException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInArticleContentSchema": f"{__name__}.schemas",
    "LinkedInClient": f"{__name__}.client",
    "LinkedInFeedDistributionEnum": f"{__name__}.schemas",
    "LinkedInForbiddenException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInLifecycleStateEnum": f"{__name__}.schemas",
    "LinkedInMediaUploadSchema": f"{__name__}.schemas",
    "LinkedInOAuthClient": f"{__name__}.oauth",
    "LinkedInPostCreateSchema": f"{__name__}.schemas",
    "LinkedInPostResultSchema": f"{__name__}.schemas",
    "LinkedInRateLimitException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInTokenSchema": f"{__name__}.schemas",
    "LinkedInUnauthorizedException": "tempest_fastapi_sdk.exceptions.integration",
    "LinkedInUserInfoSchema": f"{__name__}.schemas",
    "LinkedInVisibilityEnum": f"{__name__}.schemas",
    "linkedin_http_client": f"{__name__}.environment",
    "validate_linkedin_api_version": f"{__name__}.environment",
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
    "LINKEDIN_API_VERSION",
    "LINKEDIN_AUTH_URL",
    "LINKEDIN_BASE_URL",
    "LINKEDIN_ORGANIZATION_SCOPES",
    "LINKEDIN_PERSONAL_SCOPES",
    "LINKEDIN_RESTLI_ID_HEADER",
    "LINKEDIN_RESTLI_PROTOCOL_HEADER",
    "LINKEDIN_RESTLI_PROTOCOL_VERSION",
    "LINKEDIN_TOKEN_URL",
    "LINKEDIN_USERINFO_PATH",
    "LINKEDIN_VERSION_HEADER",
    "LinkedInApiException",
    "LinkedInArticleContentSchema",
    "LinkedInClient",
    "LinkedInFeedDistributionEnum",
    "LinkedInForbiddenException",
    "LinkedInLifecycleStateEnum",
    "LinkedInMediaUploadSchema",
    "LinkedInOAuthClient",
    "LinkedInPostCreateSchema",
    "LinkedInPostResultSchema",
    "LinkedInRateLimitException",
    "LinkedInTokenSchema",
    "LinkedInUnauthorizedException",
    "LinkedInUserInfoSchema",
    "LinkedInVisibilityEnum",
    "linkedin_http_client",
    "validate_linkedin_api_version",
]
