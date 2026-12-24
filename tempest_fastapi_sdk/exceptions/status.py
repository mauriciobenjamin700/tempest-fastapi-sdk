"""Exception raised by :class:`tempest_fastapi_sdk.core.StatusTransitions`."""

from tempest_common.status import InvalidStatusTransitionError

from tempest_fastapi_sdk.exceptions.conflict import ConflictException


class InvalidStatusTransitionException(  # noqa: N818
    ConflictException, InvalidStatusTransitionError
):
    """Raised when a status change is not in the table (HTTP ``409``).

    ``details`` carries ``current``, ``target`` and ``allowed``. Also a
    :class:`tempest_common.status.InvalidStatusTransitionError`, so code without
    a web framework catches it by that name, and
    :meth:`~tempest_fastapi_sdk.core.StatusTransitions.ensure` raises this class
    when the table was built without ``exception=``.
    """

    message: str = "This status change is not allowed"
    code: str = "INVALID_STATUS_TRANSITION"


__all__: list[str] = [
    "InvalidStatusTransitionException",
]
