"""Allowed status changes of an entity, declared as a table.

Re-exported from :mod:`tempest_common.status.transitions` (``tempest-common``).
Every name below is the object defined there, not a copy. The refusal raised by
default is :class:`~tempest_fastapi_sdk.exceptions.InvalidStatusTransitionException`,
registered here without importing FastAPI.
"""

from tempest_common.status.transitions import (
    InvalidStatusTransitionError as InvalidStatusTransitionError,
)
from tempest_common.status.transitions import StatusTransitions as StatusTransitions

from tempest_fastapi_sdk._extracted_errors import register_extracted_errors

register_extracted_errors("tempest_common.status")

__all__: list[str] = [
    "InvalidStatusTransitionError",
    "StatusTransitions",
]
