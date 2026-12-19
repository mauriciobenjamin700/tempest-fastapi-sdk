"""404 Not Found exception."""

from tempest_common.errors import NotFoundError

from tempest_fastapi_sdk.exceptions.base import AppException


class NotFoundException(AppException, NotFoundError):  # noqa: N818
    """Raised when a single resource cannot be located.

    Use for ``get_by_id`` / ``get_by_email`` style lookups. NEVER use
    for collection endpoints — those should return ``[]`` instead.

    Also a :class:`tempest_common.errors.NotFoundError` (#1104), so code
    without a web framework catches it with ``except NotFoundError``, and
    ``tempest_common.errors.make_error(NotFoundError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 404
    message: str = "Resource not found"
    code: str = "NOT_FOUND"


__all__: list[str] = [
    "NotFoundException",
]
