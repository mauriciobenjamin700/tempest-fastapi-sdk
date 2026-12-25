"""Endpoints, protocol headers and HTTP client factory for LinkedIn APIs.

Re-exported from :mod:`tempest_integrations.social.linkedin.environment`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_API_VERSION as LINKEDIN_API_VERSION,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_AUTH_URL as LINKEDIN_AUTH_URL,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_BASE_URL as LINKEDIN_BASE_URL,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_ORGANIZATION_SCOPES as LINKEDIN_ORGANIZATION_SCOPES,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_PERSONAL_SCOPES as LINKEDIN_PERSONAL_SCOPES,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_RESTLI_ID_HEADER as LINKEDIN_RESTLI_ID_HEADER,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_RESTLI_PROTOCOL_HEADER as LINKEDIN_RESTLI_PROTOCOL_HEADER,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_RESTLI_PROTOCOL_VERSION as LINKEDIN_RESTLI_PROTOCOL_VERSION,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_TOKEN_URL as LINKEDIN_TOKEN_URL,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_USERINFO_PATH as LINKEDIN_USERINFO_PATH,
)
from tempest_integrations.social.linkedin.environment import (
    LINKEDIN_VERSION_HEADER as LINKEDIN_VERSION_HEADER,
)
from tempest_integrations.social.linkedin.environment import (
    linkedin_http_client as linkedin_http_client,
)
from tempest_integrations.social.linkedin.environment import (
    validate_linkedin_api_version as validate_linkedin_api_version,
)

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
    "linkedin_http_client",
    "validate_linkedin_api_version",
]
