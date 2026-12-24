"""Value objects, protocols and shared checks of the OAuth2 / OIDC clients.

Re-exported from :mod:`tempest_common.security.oauth.base` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.oauth.base``,
the module whose code reads it.

``OAuthError`` and ``OAuthProviderUnavailableException`` are the SDK's own
classes, from :mod:`tempest_fastapi_sdk.exceptions.oauth`: the clients build
them through ``tempest_common.errors.make_error``.
"""

from tempest_common.security.oauth.base import (
    OAuthAudienceVerifier as OAuthAudienceVerifier,
)
from tempest_common.security.oauth.base import OAuthClient as OAuthClient
from tempest_common.security.oauth.base import OAuthTokens as OAuthTokens
from tempest_common.security.oauth.base import OAuthUser as OAuthUser
from tempest_common.security.oauth.base import _as_bool as _as_bool
from tempest_common.security.oauth.base import _assert_audience as _assert_audience
from tempest_common.security.oauth.base import (
    generate_oauth_state as generate_oauth_state,
)

from tempest_fastapi_sdk.exceptions.oauth import OAuthError as OAuthError
from tempest_fastapi_sdk.exceptions.oauth import (
    OAuthProviderUnavailableException as OAuthProviderUnavailableException,
)

__all__: list[str] = [
    "OAuthAudienceVerifier",
    "OAuthClient",
    "OAuthError",
    "OAuthProviderUnavailableException",
    "OAuthTokens",
    "OAuthUser",
    "generate_oauth_state",
]
