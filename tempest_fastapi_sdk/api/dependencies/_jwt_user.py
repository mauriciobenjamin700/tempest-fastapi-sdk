"""From verified claims to the user a route receives.

The half of :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency` that
runs after the token was decoded, apart so that
``UserAuthService.current_user_dependency`` can hook in what has to happen
between the two without a public parameter for it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends

from tempest_fastapi_sdk.exceptions.unauthorized import UnauthorizedException

INVALID_TOKEN_CHALLENGE: str = 'Bearer error="invalid_token"'
"""``WWW-Authenticate`` of a ``401`` whose token was refused (RFC 6750 §3.1).

Sent for a token that is malformed, badly signed, expired, of a type the
route does not accept, or whose subject the loader declined: RFC 6750 files
all of them under ``invalid_token``."""


def build_jwt_user_dependency[UserT](
    decode_bearer: Callable[..., Awaitable[dict[str, Any] | None]],
    user_loader: Callable[..., Awaitable[UserT | None]],
    *,
    soft: bool,
    subject_claim: str,
    error_message: str,
    session_dependency: Callable[..., Any] | None,
    before_load: Callable[[dict[str, Any], Any], Awaitable[None]] | None = None,
) -> Callable[..., Awaitable[UserT | None]]:
    """Build the dependency that turns decoded claims into the user.

    Args:
        decode_bearer (Callable[..., Awaitable[dict[str, Any] | None]]): The
            dependency yielding the claims, or ``None`` for a request that
            is served without a user.
        user_loader (Callable[..., Awaitable[UserT | None]]): Resolves the
            subject; see
            :func:`~tempest_fastapi_sdk.api.make_jwt_user_dependency`.
        soft (bool): Yield ``None`` instead of raising when the subject is
            absent or declined.
        subject_claim (str): The claim that carries the user id.
        error_message (str): Message of the ``401``.
        session_dependency (Callable[..., Any] | None): The request-scoped
            session provider; ``None`` calls the loader with the subject
            alone.
        before_load (Callable[[dict[str, Any], Any], Awaitable[None]] | None):
            Awaited with the claims and the request session (``None``
            without a ``session_dependency``) right before the loader runs,
            while the request session has not queried on its behalf yet.

    Returns:
        Callable[..., Awaitable[UserT | None]]: The FastAPI dependency.
    """

    async def _resolve(
        payload: dict[str, Any] | None, *loader_session: Any
    ) -> UserT | None:
        """Load the user the claims name and apply the ``soft`` rule.

        The loader is documented as the seam where a service refuses a
        subject — deactivated account, id that no longer resolves, malformed
        subject. Returning ``None`` there used to reach the handler as
        ``None``, so the route answered 200 with a user the loader had
        rejected, and deactivating an account had no effect until the access
        token expired. A declined subject is the same outcome as an absent
        one, so it gets the same answer.

        Args:
            payload (dict[str, Any] | None): The verified claims.
            *loader_session (Any): The request session, when shared.

        Returns:
            UserT | None: The user, or ``None``.

        Raises:
            UnauthorizedException: When the token names nobody, or the
                loader declined the subject, and ``soft`` is ``False``.
        """
        if payload is None:
            return None
        subject = payload.get(subject_claim)
        user: UserT | None = None
        if subject is not None:
            if before_load is not None:
                await before_load(payload, *(loader_session or (None,)))
            user = await user_loader(subject, *loader_session)
        if user is None and not soft:
            raise UnauthorizedException(
                message=error_message,
                headers={"WWW-Authenticate": INVALID_TOKEN_CHALLENGE},
            )
        return user

    if session_dependency is None:

        async def _current_user_owns_session(
            payload: dict[str, Any] | None = Depends(decode_bearer),
        ) -> UserT | None:
            return await _resolve(payload)

        dependency = _current_user_owns_session

    else:

        async def _current_user_shared_session(
            payload: dict[str, Any] | None = Depends(decode_bearer),
            session: Any = Depends(session_dependency),
        ) -> UserT | None:
            return await _resolve(payload, session)

        dependency = _current_user_shared_session

    dependency.__doc__ = "Decode the bearer JWT and resolve the authenticated user."
    return dependency


__all__: list[str] = [
    "INVALID_TOKEN_CHALLENGE",
    "build_jwt_user_dependency",
]
