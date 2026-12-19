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
when a category of ``tempest_common.errors`` has no SDK class here.
"""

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

from tempest_fastapi_sdk.exceptions.conflict import ConflictException
from tempest_fastapi_sdk.exceptions.forbidden import ForbiddenException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.too_many_requests import (
    TooManyRequestsException,
)
from tempest_fastapi_sdk.exceptions.unauthorized import UnauthorizedException
from tempest_fastapi_sdk.exceptions.upload import FileTooLargeException
from tempest_fastapi_sdk.exceptions.validation import ValidationException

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


def register_common_error_classes() -> None:
    """Register :data:`COMMON_ERROR_CLASSES` in ``tempest_common.errors``.

    Idempotent: registering again replaces each class with itself. The
    registry is process-wide, one per process, shared with
    ``tempest-agents`` from its 0.1.1 on.
    """
    for error_class, replacement in COMMON_ERROR_CLASSES.items():
        register_error_class(error_class, replacement)


__all__: list[str] = [
    "COMMON_ERROR_CLASSES",
    "register_common_error_classes",
]
