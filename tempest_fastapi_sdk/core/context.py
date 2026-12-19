"""Context variables propagated across the request lifecycle.

Re-exported from :mod:`tempest_common.context.request_id` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.context.request_id``,
the module whose code reads it.
"""

from tempest_common.context.request_id import clear_request_id as clear_request_id
from tempest_common.context.request_id import get_request_id as get_request_id
from tempest_common.context.request_id import request_id_ctx as request_id_ctx
from tempest_common.context.request_id import set_request_id as set_request_id

__all__: list[str] = [
    "clear_request_id",
    "get_request_id",
    "request_id_ctx",
    "set_request_id",
]
