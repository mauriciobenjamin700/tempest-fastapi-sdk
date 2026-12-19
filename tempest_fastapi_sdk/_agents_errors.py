"""Make the ``tempest-agents`` core raise the SDK's exceptions (#1099).

Since 1.3.1 the AI core lives in ``tempest-agents``, which never imports a
web framework: its raise sites build the exception through
:func:`tempest_agents.errors.make_error`, and with nothing registered that
is a plain :class:`tempest_agents.errors.TempestAgentsError`. Before 1.3.1
the same raise sites raised
:class:`~tempest_fastapi_sdk.exceptions.ValidationException` and
:class:`~tempest_fastapi_sdk.exceptions.FileTooLargeException`, which
inherit from ``fastapi.HTTPException``: a service without
``register_exception_handlers`` still answered ``422``/``413``. Registering
the SDK classes as the factories keeps that behaviour.

The factories import :mod:`tempest_fastapi_sdk.exceptions` (and so FastAPI)
only when the core raises, never at import: ``import
tempest_fastapi_sdk.genai`` stays framework-free, as
``tests/test_lazy_init_guard.py`` and
``tests/test_ai_core_framework_free_guard.py`` measure.

:func:`register_sdk_error_factories` is called by the ``__init__`` of
``tempest_fastapi_sdk.genai`` and of ``tempest_fastapi_sdk.agents``. A
package ``__init__`` runs before any of its submodules, so every
``tempest_fastapi_sdk.genai.*``/``agents.*`` import registers before core
code can raise through that path.
"""

from __future__ import annotations

from typing import Any

from tempest_agents.errors import ErrorFactory, ErrorKindEnum, register_error_factory


def _validation_exception(
    message: str, /, *, code: str | None, details: dict[str, Any]
) -> BaseException:
    """Build the SDK's ``ValidationException`` (``422``).

    Args:
        message (str): Human-readable explanation from the raise site.
        code (str | None): The raise site's ``code``; ``None`` keeps the
            class default.
        details (dict[str, Any]): Context attached by the raise site.

    Returns:
        BaseException: The :class:`~tempest_fastapi_sdk.exceptions.ValidationException`.
    """
    from tempest_fastapi_sdk.exceptions import ValidationException

    return ValidationException(message, code=code, details=details)


def _not_found_exception(
    message: str, /, *, code: str | None, details: dict[str, Any]
) -> BaseException:
    """Build the SDK's ``NotFoundException`` (``404``).

    Args:
        message (str): Human-readable explanation from the raise site.
        code (str | None): The raise site's ``code``; ``None`` keeps the
            class default.
        details (dict[str, Any]): Context attached by the raise site.

    Returns:
        BaseException: The :class:`~tempest_fastapi_sdk.exceptions.NotFoundException`.
    """
    from tempest_fastapi_sdk.exceptions import NotFoundException

    return NotFoundException(message, code=code, details=details)


def _forbidden_exception(
    message: str, /, *, code: str | None, details: dict[str, Any]
) -> BaseException:
    """Build the SDK's ``ForbiddenException`` (``403``).

    Args:
        message (str): Human-readable explanation from the raise site.
        code (str | None): The raise site's ``code``; ``None`` keeps the
            class default.
        details (dict[str, Any]): Context attached by the raise site.

    Returns:
        BaseException: The :class:`~tempest_fastapi_sdk.exceptions.ForbiddenException`.
    """
    from tempest_fastapi_sdk.exceptions import ForbiddenException

    return ForbiddenException(message, code=code, details=details)


def _file_too_large_exception(
    message: str, /, *, code: str | None, details: dict[str, Any]
) -> BaseException:
    """Build the SDK's ``FileTooLargeException`` (``413``).

    Args:
        message (str): Human-readable explanation from the raise site.
        code (str | None): The raise site's ``code``; ``None`` keeps the
            class default.
        details (dict[str, Any]): Context attached by the raise site.

    Returns:
        BaseException: The SDK's
        :class:`~tempest_fastapi_sdk.exceptions.FileTooLargeException`.
    """
    from tempest_fastapi_sdk.exceptions import FileTooLargeException

    return FileTooLargeException(message, code=code, details=details)


SDK_ERROR_FACTORIES: dict[ErrorKindEnum, ErrorFactory] = {
    ErrorKindEnum.INVALID_INPUT: _validation_exception,
    ErrorKindEnum.NOT_FOUND: _not_found_exception,
    ErrorKindEnum.FORBIDDEN: _forbidden_exception,
    ErrorKindEnum.PAYLOAD_TOO_LARGE: _file_too_large_exception,
}
"""The SDK exception builder registered for each ``tempest-agents`` kind."""


def register_sdk_error_factories() -> None:
    """Register :data:`SDK_ERROR_FACTORIES` in ``tempest-agents``.

    Idempotent: registering again replaces each factory with itself. The
    registry is process-wide, so a project that imports the SDK and also
    calls ``tempest_agents`` directly gets the SDK exceptions from both.
    """
    for kind, factory in SDK_ERROR_FACTORIES.items():
        register_error_factory(kind, factory)
