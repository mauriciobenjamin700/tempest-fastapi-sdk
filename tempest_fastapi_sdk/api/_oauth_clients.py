"""The Google and GitHub OAuth clients and the base they share.

Re-exported from :mod:`tempest_common.security.oauth.clients` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.oauth.clients``,
the module whose code reads it.
"""

from tempest_common.security.oauth.clients import GitHubOAuthClient as GitHubOAuthClient
from tempest_common.security.oauth.clients import GoogleOAuthClient as GoogleOAuthClient
from tempest_common.security.oauth.clients import _BaseOAuthClient as _BaseOAuthClient
from tempest_common.security.oauth.clients import (
    _with_verified_github_email as _with_verified_github_email,
)

__all__: list[str] = [
    "GitHubOAuthClient",
    "GoogleOAuthClient",
]
