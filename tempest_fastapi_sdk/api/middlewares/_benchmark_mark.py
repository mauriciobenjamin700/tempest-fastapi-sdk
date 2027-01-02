"""The mark that lets a benchmark through the rate limit.

It lives in the ASGI scope, which only code running in the process writes: a
server builds the scope from the connection, and a client's headers stay under
``headers``. So no request from the network can carry it.
"""

from __future__ import annotations

from typing import Final

from starlette.types import Scope

UNLIMITED_KEY: Final[str] = "tempest.benchmark_unlimited"
"""Scope key :func:`~tempest_fastapi_sdk.testing.benchmark_route` sets."""


def is_unlimited(scope: Scope) -> bool:
    """Tell whether a request comes from a benchmark that skips the rate limit.

    Args:
        scope (Scope): The ASGI scope.

    Returns:
        bool: Whether the limiter should let it pass uncounted.
    """
    return scope.get(UNLIMITED_KEY) is True


__all__: list[str] = ["UNLIMITED_KEY", "is_unlimited"]
