"""Make ``tempest_common.errors.make_error`` build the SDK's exceptions (#1104).

Since ``tempest-common`` 0.3.0 the framework-free code of the Tempest
packages raises through :func:`tempest_common.errors.make_error`, which
builds a plain :class:`~tempest_common.errors.TempestError` category
(``InvalidInputError``, ``NotFoundError``...) unless a web layer registered
its own class. Each SDK category inherits from the matching common one
(``class ValidationException(AppException, InvalidInputError)``), so
registering it with :func:`tempest_common.errors.register_error_class`
makes ``make_error`` return the SDK class: a ``fastapi.HTTPException`` that
answers its status even without ``register_exception_handlers``, and that
an ``except InvalidInputError`` written without FastAPI still catches.

:func:`register_common_error_classes` runs when
:mod:`tempest_fastapi_sdk.exceptions` is imported. Every submodule of the
package (``exceptions.base``, which the root's ``AppException`` comes from,
included) imports that ``__init__`` first, so any use of an SDK exception
has registered them. ``tests/test_common_error_registry_guard.py`` fails
when a ``TempestError`` subclass of ``tempest-common`` has no SDK class here.

Since ``tempest-common`` 0.4.0 the specific errors are registered too
(:data:`SPECIFIC_ERROR_CLASSES`): ``make_error`` never falls back from a
specific class (``PasswordTooLongError``) to its category's registration,
so without its own entry the re-exported ``PasswordUtils`` would raise a
plain ``PasswordTooLongError`` that FastAPI answers with a ``500``. The
same call registers :class:`~tempest_fastapi_sdk.exceptions.AppException`
as a denial type of the re-exported ``@requires``
(:func:`tempest_common.authz.register_denial_type`), so a guard that raises
it does not warn.
"""

from tempest_common.authz.requires import register_denial_type
from tempest_common.errors import (
    ConflictError,
    ForbiddenError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    TempestError,
    TooManyRequestsError,
    UnauthorizedError,
    register_error_class,
)
from tempest_common.eventsourcing.errors import WrongExpectedVersionError
from tempest_common.schemas.query_errors import OrderByNotAllowedError
from tempest_common.security.errors import (
    ExpiredSignedURLError,
    ExpiredTokenError,
    InvalidSignedURLError,
    InvalidTokenError,
    PasswordTooLongError,
)

from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.conflict import ConflictException
from tempest_fastapi_sdk.exceptions.eventsourcing import (
    WrongExpectedVersionException,
)
from tempest_fastapi_sdk.exceptions.forbidden import ForbiddenException
from tempest_fastapi_sdk.exceptions.jwt import (
    ExpiredTokenException,
    InvalidTokenException,
)
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.signed_url import (
    ExpiredSignedURLException,
    InvalidSignedURLException,
)
from tempest_fastapi_sdk.exceptions.too_many_requests import (
    TooManyRequestsException,
)
from tempest_fastapi_sdk.exceptions.unauthorized import UnauthorizedException
from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException
from tempest_fastapi_sdk.exceptions.validation import (
    OrderByNotAllowedException,
    PasswordTooLongException,
    ValidationException,
)

COMMON_ERROR_CLASSES: dict[type[TempestError], type[TempestError]] = {
    InvalidInputError: ValidationException,
    NotFoundError: NotFoundException,
    ForbiddenError: ForbiddenException,
    UnauthorizedError: UnauthorizedException,
    ConflictError: ConflictException,
    PayloadTooLargeError: FileTooLargeException,
    TooManyRequestsError: TooManyRequestsException,
}
"""The SDK class registered for each ``tempest_common.errors`` category."""

SPECIFIC_ERROR_CLASSES: dict[type[TempestError], type[TempestError]] = {
    PasswordTooLongError: PasswordTooLongException,
    InvalidTokenError: InvalidTokenException,
    ExpiredTokenError: ExpiredTokenException,
    InvalidSignedURLError: InvalidSignedURLException,
    ExpiredSignedURLError: ExpiredSignedURLException,
    OrderByNotAllowedError: OrderByNotAllowedException,
    WrongExpectedVersionError: WrongExpectedVersionException,
}
"""The SDK class registered for each specific error of ``tempest-common``.

From ``tempest_common.security.errors``, ``tempest_common.schemas.query_errors``
and ``tempest_common.eventsourcing.errors`` (0.4.0). Each SDK class inherits
from its own SDK category and from the common class, and accepts the
``(message, /, *, code, details)`` form ``make_error`` calls.
"""


def register_common_error_classes() -> None:
    """Register the SDK classes and the SDK's denial type in ``tempest-common``.

    Registers :data:`COMMON_ERROR_CLASSES` and :data:`SPECIFIC_ERROR_CLASSES`
    with :func:`tempest_common.errors.register_error_class`, and
    :class:`~tempest_fastapi_sdk.exceptions.AppException` with
    :func:`tempest_common.authz.register_denial_type`.

    Idempotent: registering again replaces each class with itself, and the
    denial type is registered once. The registries are process-wide, one
    per process, shared with ``tempest-agents`` from its 0.1.1 on.
    """
    for error_class, replacement in (
        *COMMON_ERROR_CLASSES.items(),
        *SPECIFIC_ERROR_CLASSES.items(),
    ):
        register_error_class(error_class, replacement)
    register_denial_type(AppException)


__all__: list[str] = [
    "COMMON_ERROR_CLASSES",
    "SPECIFIC_ERROR_CLASSES",
    "register_common_error_classes",
]
