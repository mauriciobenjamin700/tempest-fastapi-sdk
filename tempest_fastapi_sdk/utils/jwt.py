"""JWT encode/decode helpers backed by PyJWT.

Re-exported from :mod:`tempest_common.security.jwt`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.jwt``, the module whose code reads it.

The common code raises ``InvalidTokenError``/``ExpiredTokenError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before.
"""

from tempest_common.security.jwt import JWTUtils as JWTUtils

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "JWTUtils",
]
