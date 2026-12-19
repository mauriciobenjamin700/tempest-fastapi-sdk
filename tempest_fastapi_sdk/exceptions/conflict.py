"""409 Conflict exception."""

from tempest_common.errors import ConflictError

from tempest_fastapi_sdk.exceptions.base import AppException


class ConflictException(AppException, ConflictError):  # noqa: N818
    """Raised when a write would violate a uniqueness/integrity rule.

    Typically surfaced by the repository when SQLAlchemy raises an
    ``IntegrityError`` on insert/update.

    Also a :class:`tempest_common.errors.ConflictError` (#1104), so code
    without a web framework catches it with ``except ConflictError``, and
    ``tempest_common.errors.make_error(ConflictError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 409
    message: str = "Resource conflict"
    code: str = "CONFLICT"


__all__: list[str] = [
    "ConflictException",
]
