"""Hosts, endpoints, scopes and HTTP client factory for the Instagram API.

Re-exported from :mod:`tempest_integrations.social.instagram.environment`
(``tempest-integrations``). Every name below is the object defined there, not a copy.
"""

from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_AUTH_URL as INSTAGRAM_AUTH_URL,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_BASE_URL as INSTAGRAM_BASE_URL,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_FACEBOOK_BASE_URL as INSTAGRAM_FACEBOOK_BASE_URL,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_GRAPH_VERSION as INSTAGRAM_GRAPH_VERSION,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_LONG_LIVED_TOKEN_PATH as INSTAGRAM_LONG_LIVED_TOKEN_PATH,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_PUBLISHING_SCOPES as INSTAGRAM_PUBLISHING_SCOPES,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_REFRESH_TOKEN_PATH as INSTAGRAM_REFRESH_TOKEN_PATH,
)
from tempest_integrations.social.instagram.environment import (
    INSTAGRAM_TOKEN_URL as INSTAGRAM_TOKEN_URL,
)
from tempest_integrations.social.instagram.environment import (
    instagram_http_client as instagram_http_client,
)
from tempest_integrations.social.instagram.environment import (
    validate_instagram_graph_version as validate_instagram_graph_version,
)

__all__: list[str] = [
    "INSTAGRAM_AUTH_URL",
    "INSTAGRAM_BASE_URL",
    "INSTAGRAM_FACEBOOK_BASE_URL",
    "INSTAGRAM_GRAPH_VERSION",
    "INSTAGRAM_LONG_LIVED_TOKEN_PATH",
    "INSTAGRAM_PUBLISHING_SCOPES",
    "INSTAGRAM_REFRESH_TOKEN_PATH",
    "INSTAGRAM_TOKEN_URL",
    "instagram_http_client",
    "validate_instagram_graph_version",
]
