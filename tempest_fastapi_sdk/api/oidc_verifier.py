"""Offline verification of a realm's signed access tokens against its JWK Set.

Re-exported from :mod:`tempest_common.security.oauth.verifier` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.oauth.verifier``,
the module whose code reads it.

It raises the SDK's exceptions (``OAuthTokenRejectedException``,
``OAuthTokenAudienceMismatchException``, ``OAuthProviderUnavailableException``)
through ``tempest_common.errors.make_error``.

Requires the ``[oidc]`` extra (PyJWT + ``cryptography``), imported when
:class:`OIDCTokenVerifier` is instantiated.
"""

from tempest_common.security.oauth.verifier import (
    ALWAYS_REQUIRED_CLAIMS as ALWAYS_REQUIRED_CLAIMS,
)
from tempest_common.security.oauth.verifier import (
    OIDCTokenVerifier as OIDCTokenVerifier,
)

__all__: list[str] = [
    "ALWAYS_REQUIRED_CLAIMS",
    "OIDCTokenVerifier",
]
