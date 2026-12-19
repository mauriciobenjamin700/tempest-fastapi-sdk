"""Make the ``tempest-agents`` core raise the SDK's exceptions (#1099, #1104).

The AI core lives in ``tempest-agents``, which never imports a web
framework: its raise sites build the exception through
``make_error(ErrorKindEnum.X, ...)``. Since ``tempest-agents`` 0.1.1 its
``errors`` module re-exports :mod:`tempest_common.errors`, so there is one
registry per process. Importing :mod:`tempest_fastapi_sdk.exceptions`
registers the SDK class of every category there
(:mod:`tempest_fastapi_sdk.exceptions._common_errors`), and from then on the
core gets ``ValidationException``/``FileTooLargeException``..., which
inherit from ``fastapi.HTTPException``: a service without
``register_exception_handlers`` still answers ``422``/``413``, as before
1.3.1.

What this module adds is the case where nothing imported the exceptions
yet. ``import tempest_fastapi_sdk.genai`` must stay framework-free
(``tests/test_lazy_init_guard.py`` and
``tests/test_ai_core_framework_free_guard.py`` measure it), so it cannot
import them eagerly. Instead it registers one factory per kind that imports
them only when the core raises, and builds the class registered for the
kind's category. A factory wins over the class registry for a kind, and
both build the same class.

:func:`register_sdk_error_factories` is called by the ``__init__`` of
``tempest_fastapi_sdk.genai`` and of ``tempest_fastapi_sdk.agents``. A
package ``__init__`` runs before any of its submodules, so every
``tempest_fastapi_sdk.genai.*``/``agents.*`` import registers before core
code can raise through that path.
"""

from __future__ import annotations

from typing import Any

from tempest_common.errors import (
    DEFAULT_ERRORS,
    ErrorFactory,
    ErrorKindEnum,
    register_error_factory,
)


class _LazySDKErrorFactory:
    """Build the SDK exception of one kind, importing it on first use.

    Attributes:
        kind (ErrorKindEnum): The kind this factory is registered for.
    """

    def __init__(self, kind: ErrorKindEnum) -> None:
        """Initialize the factory.

        Args:
            kind (ErrorKindEnum): The kind this factory builds.
        """
        self.kind: ErrorKindEnum = kind

    def __call__(
        self, message: str, /, *, code: str | None, details: dict[str, Any]
    ) -> BaseException:
        """Build the SDK class registered for the kind's category.

        Args:
            message (str): Human-readable explanation from the raise site.
            code (str | None): The raise site's ``code``; ``None`` keeps the
                class default.
            details (dict[str, Any]): Context attached by the raise site.

        Returns:
            BaseException: The SDK exception, a ``fastapi.HTTPException``.
        """
        from tempest_fastapi_sdk.exceptions._common_errors import (
            COMMON_ERROR_CLASSES,
        )

        sdk_class = COMMON_ERROR_CLASSES[DEFAULT_ERRORS[self.kind]]
        return sdk_class(message, code=code, details=details)

    def __repr__(self) -> str:
        """Return a debug representation naming the kind.

        Returns:
            str: ``_LazySDKErrorFactory(<kind>)``.
        """
        return f"_LazySDKErrorFactory({self.kind.value})"


SDK_ERROR_FACTORIES: dict[ErrorKindEnum, ErrorFactory] = {
    kind: _LazySDKErrorFactory(kind) for kind in ErrorKindEnum
}
"""The lazy SDK exception builder registered for each kind."""


def register_sdk_error_factories() -> None:
    """Register :data:`SDK_ERROR_FACTORIES` in ``tempest_common.errors``.

    Idempotent: registering again replaces each factory with itself. The
    registry is process-wide and shared with ``tempest-agents``, so a
    project that imports the SDK and also calls ``tempest_agents`` directly
    gets the SDK exceptions from both.
    """
    for kind, factory in SDK_ERROR_FACTORIES.items():
        register_error_factory(kind, factory)
