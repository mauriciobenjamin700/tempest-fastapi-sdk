"""OAuth2 / OIDC client helpers for third-party social login.

Three concrete clients out of the box:

- ``GoogleOAuthClient`` — Google identity, uses the OIDC discovery
  document at ``https://accounts.google.com/.well-known/openid-configuration``.
- ``GitHubOAuthClient`` — GitHub OAuth (not full OIDC; user info is
  fetched from ``GET /user`` instead of an ``id_token``).
- ``OIDCProvider`` — generic discovery-driven OIDC client; works
  with any conformant IdP (Auth0, Keycloak, Okta, Microsoft Entra,
  Cognito). Pass it an
  :class:`~tempest_fastapi_sdk.api.oidc_verifier.OIDCTokenVerifier` to
  check realm-signed tokens offline instead of asking the IdP.

The clients **only** cover the OAuth2 dance — generating an
authorize URL, exchanging the code for tokens, fetching the user.
Storing the user / minting your own session token / wiring an
``HttpOnly`` cookie are decisions left to the service.

Requires the ``[http]`` extra (uses ``HTTPClient`` under the hood).
"""

from __future__ import annotations

from tempest_fastapi_sdk.api._oauth_base import (
    OAuthAudienceVerifier as OAuthAudienceVerifier,
)
from tempest_fastapi_sdk.api._oauth_base import OAuthClient as OAuthClient
from tempest_fastapi_sdk.api._oauth_base import OAuthError as OAuthError
from tempest_fastapi_sdk.api._oauth_base import (
    OAuthProviderUnavailableException as OAuthProviderUnavailableException,
)
from tempest_fastapi_sdk.api._oauth_base import OAuthTokens as OAuthTokens
from tempest_fastapi_sdk.api._oauth_base import OAuthUser as OAuthUser
from tempest_fastapi_sdk.api._oauth_base import _as_bool as _as_bool
from tempest_fastapi_sdk.api._oauth_base import _assert_audience as _assert_audience
from tempest_fastapi_sdk.api._oauth_base import (
    generate_oauth_state as generate_oauth_state,
)
from tempest_fastapi_sdk.api._oauth_clients import (
    GitHubOAuthClient as GitHubOAuthClient,
)
from tempest_fastapi_sdk.api._oauth_clients import (
    GoogleOAuthClient as GoogleOAuthClient,
)
from tempest_fastapi_sdk.api._oauth_clients import _BaseOAuthClient as _BaseOAuthClient
from tempest_fastapi_sdk.api._oauth_clients import (
    _with_verified_github_email as _with_verified_github_email,
)
from tempest_fastapi_sdk.api._oauth_oidc import OIDCProvider as OIDCProvider

__all__: list[str] = [
    "GitHubOAuthClient",
    "GoogleOAuthClient",
    "OAuthClient",
    "OAuthError",
    "OAuthProviderUnavailableException",
    "OAuthTokens",
    "OAuthUser",
    "OIDCProvider",
    "generate_oauth_state",
]
