"""FastAPI dependency that gates a route on a feature flag."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.exceptions import AppException
from tempest_fastapi_sdk.flags.service import FeatureFlags

if TYPE_CHECKING:
    from fastapi.dependencies.models import Dependant
    from starlette.requests import Request


class _FlagGate:
    """The dependency :func:`make_flag_dependency` returns.

    A class rather than a closure so the SDK exception handlers can find
    the gate in a route's dependency tree (see :func:`failed_flag_gate`)
    and answer the gate's error when FastAPI fails the request before
    resolving dependencies.
    """

    def __init__(
        self,
        flags: FeatureFlags,
        name: str,
        *,
        enabled: bool,
        status_code: int,
        detail: str,
        code: str,
    ) -> None:
        """Store the gate's configuration.

        Args:
            flags (FeatureFlags): The feature-flag service to query.
            name (str): The flag name to check.
            enabled (bool): The flag state the route requires.
            status_code (int): Status code raised when the gate fails.
            detail (str): Message for the error envelope.
            code (str): Machine-readable error code for the envelope.
        """
        self.flags: FeatureFlags = flags
        self.name: str = name
        self.enabled: bool = enabled
        self.status_code: int = status_code
        self.detail: str = detail
        self.code: str = code

    async def passes(self) -> bool:
        """Report whether the flag is in the state the route requires.

        Returns:
            bool: ``True`` when the route may run.
        """
        return await self.flags.is_enabled(self.name) == self.enabled

    async def __call__(self) -> None:
        """Run as a FastAPI dependency.

        Raises:
            AppException: When the flag is not in the required state.
        """
        if not await self.passes():
            raise AppException(
                self.detail,
                code=self.code,
                status_code=self.status_code,
            )


def make_flag_dependency(
    flags: FeatureFlags,
    name: str,
    *,
    enabled: bool = True,
    status_code: int = 404,
    detail: str = "Feature not available",
    code: str = "FEATURE_DISABLED",
) -> Callable[[], Awaitable[None]]:
    """Build a dependency that allows a route only when a flag matches.

    Mount it via ``Depends`` (or in a router's ``dependencies=[...]``)
    to gate an endpoint behind a flag. When the flag's state differs
    from ``enabled``, the dependency raises an :class:`AppException`
    rendered through the SDK envelope — ``404`` by default so a disabled
    feature simply looks absent.

    FastAPI reads and decodes the request body **before** it resolves
    dependencies, so malformed JSON (``422``), an unparseable form
    (``400``) or a dependency declared before the gate that raises an
    ``HTTPException`` would answer before the gate runs and reveal that
    the route exists. With
    :func:`~tempest_fastapi_sdk.register_exception_handlers` installed,
    the ``HTTPException`` and ``RequestValidationError`` handlers check
    the gates of the matched route first and answer the gate's error
    when one fails, so a closed route answers the same status whatever
    the body.

    Args:
        flags (FeatureFlags): The feature-flag service to query.
        name (str): The flag name to check.
        enabled (bool): The flag state the route requires. ``True``
            (default) allows the route when the flag is on; ``False``
            allows it only when the flag is off (e.g. a deprecation
            kill-switch).
        status_code (int): Status code raised when the gate fails.
            Defaults to ``404`` (hide the feature); use ``403`` to
            signal it exists but is forbidden.
        detail (str): Message for the error envelope.
        code (str): Machine-readable error code for the envelope.

    Returns:
        Callable[[], Awaitable[None]]: An async FastAPI dependency.
    """
    return _FlagGate(
        flags,
        name,
        enabled=enabled,
        status_code=status_code,
        detail=detail,
        code=code,
    )


def _route_gates(dependant: Dependant) -> list[_FlagGate]:
    """Collect every flag gate in a dependency tree, in resolution order.

    Args:
        dependant (Dependant): The route's root dependant.

    Returns:
        list[_FlagGate]: The distinct gates found (empty when none).
    """
    gates: list[_FlagGate] = []
    pending: list[Dependant] = [dependant]
    while pending:
        current = pending.pop()
        if isinstance(current.call, _FlagGate) and current.call not in gates:
            gates.append(current.call)
        pending.extend(reversed(current.dependencies))
    return gates


async def failed_flag_gate(request: Request) -> AppException | None:
    """Return the error of the first failing flag gate on the matched route.

    Used by the SDK exception handlers: an error FastAPI raised before
    the gate dependency ran (body decoding, an earlier dependency) is
    replaced by the gate's own error when the gate fails.

    ``effective_route`` is imported here, not at the top: the handlers in
    ``api`` import this module, so a top-level import of ``api`` made
    ``import tempest_fastapi_sdk.flags`` fail in a process that had not
    loaded ``api`` yet.

    Args:
        request (Request): The request whose matched route is checked.

    Returns:
        AppException | None: The gate's error, or ``None`` when the route
        has no gate or every gate passes.
    """
    from tempest_fastapi_sdk.api.routing import effective_route

    route: object = effective_route(request.scope)
    dependant: Dependant | None = getattr(route, "dependant", None)
    if dependant is None:
        return None
    for gate in _route_gates(dependant):
        if not await gate.passes():
            return AppException(
                gate.detail,
                code=gate.code,
                status_code=gate.status_code,
            )
    return None


__all__: list[str] = ["make_flag_dependency"]
