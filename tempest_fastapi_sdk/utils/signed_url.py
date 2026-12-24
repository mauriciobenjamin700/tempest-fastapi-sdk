"""Sign and verify short-lived URLs that point at the app's own routes.

Re-exported from :mod:`tempest_common.security.signed_url`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.security.signed_url``, the module whose code reads it.

The common code raises ``InvalidSignedURLError``/``ExpiredSignedURLError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_extracted_errors``), so importing it alone
raises the SDK classes without loading FastAPI until one is raised.
"""

from tempest_common.security.signed_url import (
    SIGNED_URL_EXPIRES_PARAM as SIGNED_URL_EXPIRES_PARAM,
)
from tempest_common.security.signed_url import (
    SIGNED_URL_SIGNATURE_PARAM as SIGNED_URL_SIGNATURE_PARAM,
)
from tempest_common.security.signed_url import _require_material as _require_material
from tempest_common.security.signed_url import sign_path as sign_path
from tempest_common.security.signed_url import verify_path as verify_path

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.security")

__all__: list[str] = [
    "SIGNED_URL_EXPIRES_PARAM",
    "SIGNED_URL_SIGNATURE_PARAM",
    "sign_path",
    "verify_path",
]
