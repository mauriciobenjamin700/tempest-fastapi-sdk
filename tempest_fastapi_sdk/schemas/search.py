"""Request schema for text-search endpoints.

Re-exported from :mod:`tempest_common.schemas.search`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.schemas.search``, the module whose code reads it.

The common code raises ``InvalidInputError`` through
``tempest_common.errors.make_error``. This module registers the SDK
exceptions on import (``register_common_error_classes``), so importing it
alone keeps raising the SDK classes it raised before.
"""

from tempest_common.schemas.search import (
    DEFAULT_MAX_SEARCH_TERM as DEFAULT_MAX_SEARCH_TERM,
)
from tempest_common.schemas.search import BaseSearchSchema as BaseSearchSchema

from tempest_fastapi_sdk.exceptions._common_errors import (
    register_common_error_classes,
)

register_common_error_classes()

__all__: list[str] = [
    "DEFAULT_MAX_SEARCH_TERM",
    "BaseSearchSchema",
]
