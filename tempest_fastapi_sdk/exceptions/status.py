"""HTTP exception for ``tempest_common.status`` (#1243).

Registered in :mod:`tempest_fastapi_sdk.exceptions._common_errors`, so
``tempest_common.status.StatusTransitions.ensure`` raises an SDK exception a
route answers with ``409``.
"""

from tempest_common.status import InvalidStatusTransitionError

from tempest_fastapi_sdk.exceptions.conflict import ConflictException


class InvalidStatusTransitionException(  # noqa: N818
    ConflictException, InvalidStatusTransitionError
):
    """Raised when a status change is not in the table of allowed ones.

    ``details`` carries ``current``, ``target`` and ``allowed``.
    """

    message: str = "This status change is not allowed"
    code: str = "INVALID_STATUS_TRANSITION"


__all__: list[str] = [
    "InvalidStatusTransitionException",
]
