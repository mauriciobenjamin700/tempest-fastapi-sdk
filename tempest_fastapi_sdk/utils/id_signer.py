"""A compact, stateless signed token over one UUID, for QR codes and links.

Re-exported from :mod:`tempest_common.security.id_signer` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.security.id_signer``,
the module whose code reads it.
"""

from tempest_common.security.id_signer import IdTokenSigner as IdTokenSigner

__all__: list[str] = [
    "IdTokenSigner",
]
