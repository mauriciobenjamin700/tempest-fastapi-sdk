"""JWT-related exceptions."""

from tempest_common.security.errors import ExpiredTokenError, InvalidTokenError

from tempest_fastapi_sdk.exceptions.unauthorized import UnauthorizedException


class InvalidTokenException(UnauthorizedException, InvalidTokenError):  # noqa: N818
    """Raised when a JWT fails signature or claim validation.

    Also a :class:`tempest_common.security.errors.InvalidTokenError` (#1104):
    ``tempest_common.errors.make_error(InvalidTokenError, ...)``, which
    :class:`~tempest_common.security.JWTUtils` calls, builds this class once
    :mod:`tempest_fastapi_sdk.exceptions` is imported, and an ``except
    InvalidTokenError`` written without a web framework catches it.
    """

    message: str = "Invalid token"
    code: str = "INVALID_TOKEN"


class ExpiredTokenException(UnauthorizedException, ExpiredTokenError):  # noqa: N818
    """Raised when a JWT's ``exp`` claim is in the past.

    Also a :class:`tempest_common.security.errors.ExpiredTokenError` (#1104),
    registered like :class:`InvalidTokenException`.
    """

    message: str = "Token expired"
    code: str = "TOKEN_EXPIRED"


__all__: list[str] = [
    "ExpiredTokenException",
    "InvalidTokenException",
]
