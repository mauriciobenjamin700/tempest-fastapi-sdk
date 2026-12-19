"""403 Forbidden exception."""

from tempest_common.errors import ForbiddenError

from tempest_fastapi_sdk.exceptions.base import AppException


class ForbiddenException(AppException, ForbiddenError):  # noqa: N818
    """Raised when the caller is authenticated but lacks permission.

    Also a :class:`tempest_common.errors.ForbiddenError` (#1104), so code
    without a web framework catches it with ``except ForbiddenError``, and
    ``tempest_common.errors.make_error(ForbiddenError, ...)`` builds this
    class once :mod:`tempest_fastapi_sdk.exceptions` is imported.
    """

    status_code: int = 403
    message: str = "Forbidden"
    code: str = "FORBIDDEN"


class MFARequiredException(ForbiddenException):
    """Raised when a route needs a second factor the session never proved.

    The token is valid and the user is known, so the answer is ``403`` and
    not ``401``: logging in again with the password alone would not help.
    The client completes the two-step login (``/auth/mfa/verify``) and
    retries with the token that comes out of it.
    """

    message: str = "This operation requires a session that passed MFA"
    code: str = "MFA_REQUIRED"


__all__: list[str] = [
    "ForbiddenException",
    "MFARequiredException",
]
