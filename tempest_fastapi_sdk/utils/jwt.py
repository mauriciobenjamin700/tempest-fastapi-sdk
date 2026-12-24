"""JWT encode/decode helpers backed by PyJWT.

Re-exported from :mod:`tempest_common.security.jwt`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.jwt``, the module whose code reads it.

The common code raises ``InvalidTokenError``/``ExpiredTokenError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises the SDK classes without loading FastAPI until one is raised.
"""

from tempest_common.security.jwt import DeferredJWTUtils as DeferredJWTUtils
from tempest_common.security.jwt import JWTUtils as JWTUtils

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.security")

__all__: list[str] = [
    "DeferredJWTUtils",
    "JWTUtils",
]
