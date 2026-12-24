"""The generic OIDC client.

Re-exported from :mod:`tempest_common.security.oauth.oidc` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.oauth.oidc``,
the module whose code reads it.
"""

from tempest_common.security.oauth.oidc import OIDCProvider as OIDCProvider

__all__: list[str] = [
    "OIDCProvider",
]
