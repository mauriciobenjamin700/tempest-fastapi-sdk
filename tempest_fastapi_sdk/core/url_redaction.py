"""Hide every credential a request path or query string carries.

Re-exported from :mod:`tempest_common.redaction.url_redaction` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.redaction.url_redaction``, the
module whose code reads it.

The deprecated ``OAUTH_CALLBACK_QUERY_KEYS`` and
``OAUTH_CALLBACK_QUERY_PATTERN`` exist only here.
"""

from typing import TYPE_CHECKING

from tempest_common.redaction.url_redaction import (
    CREDENTIAL_QUERY_KEYS as CREDENTIAL_QUERY_KEYS,
)
from tempest_common.redaction.url_redaction import (
    CREDENTIAL_QUERY_PATTERN as CREDENTIAL_QUERY_PATTERN,
)
from tempest_common.redaction.url_redaction import (
    credential_query_keys as credential_query_keys,
)
from tempest_common.redaction.url_redaction import (
    credential_query_pattern as credential_query_pattern,
)
from tempest_common.redaction.url_redaction import (
    redact_request_url as redact_request_url,
)
from tempest_common.redaction.url_redaction import (
    register_credential_query_keys as register_credential_query_keys,
)

from tempest_fastapi_sdk.core.deprecation import deprecated_module_getattr

if TYPE_CHECKING:
    OAUTH_CALLBACK_QUERY_KEYS = CREDENTIAL_QUERY_KEYS
    OAUTH_CALLBACK_QUERY_PATTERN = CREDENTIAL_QUERY_PATTERN
else:
    __getattr__ = deprecated_module_getattr(__name__, globals())

__all__: list[str] = [
    "CREDENTIAL_QUERY_KEYS",
    "CREDENTIAL_QUERY_PATTERN",
    "credential_query_keys",
    "credential_query_pattern",
    "redact_request_url",
    "register_credential_query_keys",
]
