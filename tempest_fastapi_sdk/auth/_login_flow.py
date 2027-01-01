"""The throttled password login every password door runs.

``make_auth_router`` (JSON), ``make_auth_pages_router`` (HTML) and
:func:`~tempest_fastapi_sdk.sessions.make_session_router` answer a spent
budget differently — a ``429`` body versus a re-rendered form — but the
budget itself must be the same rule in all of them, or one route becomes
the way around another's limits.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from tempest_fastapi_sdk.auth.exceptions import LoginThrottledException
from tempest_fastapi_sdk.exceptions import ForbiddenException, UnauthorizedException
from tempest_fastapi_sdk.utils.throttle import login_throttle_key

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.auth.service import UserAuthService
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.exceptions import AppException
    from tempest_fastapi_sdk.utils.throttle import AttemptThrottle


async def throttled_password_check[UserT](
    check: Callable[[], Awaitable[UserT]],
    *,
    email: str,
    client_ip: str,
    login_throttle: AttemptThrottle | None,
    login_ip_throttle: AttemptThrottle | None,
    throttled_message: str,
) -> UserT:
    """Run a password check ``check`` behind the login throttles.

    The budget logic of :func:`throttled_login`, for a door whose password
    check is not :meth:`UserAuthService.login` — the JSON login of
    :func:`~tempest_fastapi_sdk.sessions.make_session_router` runs
    :meth:`~tempest_fastapi_sdk.sessions.SessionAuth.authenticate`.

    A :class:`ForbiddenException` means the password was right and the account
    may not sign in (unverified e-mail, inactive account revealed to its
    owner), so it gives the e-mail its budget back like a login does.

    Args:
        check (Callable[[], Awaitable[UserT]]): Verifies the password and
            returns the user, raising :class:`UnauthorizedException` on a
            wrong credential.
        email (str): The submitted e-mail, the per-e-mail budget's key.
        client_ip (str): The address the IP budget is keyed on.
        login_throttle (AttemptThrottle | None): Per-e-mail budget.
        login_ip_throttle (AttemptThrottle | None): Per-IP budget.
        throttled_message (str): Message of the ``429``.

    Returns:
        UserT: What ``check`` returned.

    Raises:
        LoginThrottledException: When either budget is spent.
        UnauthorizedException: On wrong credentials (counted against the
            IP budget).
    """
    ip_key = f"login-ip:{client_ip}"
    if login_ip_throttle is not None:
        await login_ip_throttle.reserve(
            ip_key,
            message=throttled_message,
            exception=LoginThrottledException,
        )
    failed = False
    try:
        email_key = login_throttle_key(email)
        if login_throttle is not None:
            attempt = await login_throttle.hit(email_key)
            if attempt.attempts > login_throttle.max_attempts:
                raise LoginThrottledException(
                    message=throttled_message,
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        try:
            user = await check()
        except UnauthorizedException:
            failed = True
            raise
        except ForbiddenException:
            if login_throttle is not None:
                await login_throttle.reset(email_key)
            raise
    finally:
        if login_ip_throttle is not None and not failed:
            await login_ip_throttle.release(ip_key)
    if login_throttle is not None:
        await login_throttle.reset(email_key)
    return user


async def throttled_login(
    service: UserAuthService,
    session: AsyncSession,
    *,
    email: str,
    password: str,
    client_ip: str,
    login_throttle: AttemptThrottle | None,
    login_ip_throttle: AttemptThrottle | None,
    throttled_message: str,
) -> BaseUserModel:
    """Run :meth:`UserAuthService.login` behind the login throttles.

    Order matters. The IP budget is **reserved** first, so a blocked source
    does not spend the e-mail budget of the address it is trying. Then the
    e-mail budget is reserved too, both before the password is checked —
    the reservation, not a later count, is what keeps a burst of
    concurrent guesses from all passing a "not blocked yet" read together.
    Both are spent identically for an e-mail without an account, so
    neither ``429`` reveals which e-mails exist. A refused login keeps its
    IP slot spent; any other outcome (success, a spent e-mail budget, an
    error that is not a wrong credential) gives the slot back, so only
    failed credential checks count against the IP. A successful login also
    clears the e-mail's key.

    Args:
        service (UserAuthService): The auth service.
        session (AsyncSession): The request-scoped DB session.
        email (str): The submitted e-mail.
        password (str): The submitted password.
        client_ip (str): The address the IP budget is keyed on.
        login_throttle (AttemptThrottle | None): Per-e-mail budget.
        login_ip_throttle (AttemptThrottle | None): Per-IP budget.
        throttled_message (str): Message of the ``429``.

    Returns:
        BaseUserModel: The authenticated user.

    Raises:
        LoginThrottledException: When either budget is spent.
        UnauthorizedException: On wrong credentials (counted against the
            IP budget).
    """

    async def check() -> BaseUserModel:
        """Verify the password through :meth:`UserAuthService.login`.

        Returns:
            BaseUserModel: The authenticated user.
        """
        return await service.login(session, email=email, password=password)

    return await throttled_password_check(
        check,
        email=email,
        client_ip=client_ip,
        login_throttle=login_throttle,
        login_ip_throttle=login_ip_throttle,
        throttled_message=throttled_message,
    )


def _retry_after(exc: AppException) -> str:
    """Read the cooldown a throttle exception carries, for ``Retry-After``.

    Args:
        exc (AppException): A ``429`` raised by a throttle.

    Returns:
        str: Whole seconds, at least ``1``.
    """
    seconds = (exc.details or {}).get("retry_after_seconds", 1)
    return str(max(int(seconds), 1))


async def require_verified_after_link(
    service: UserAuthService, session: AsyncSession, user: BaseUserModel
) -> None:
    """Keep what a mailed link did, but open no session for an unproven address.

    An activation or password-reset link may not prove the current address: it
    was mailed before the SDK recorded where links go, or the address changed
    after it was sent. Under ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` such a link
    still activates or changes the password, which is committed here, and only
    the sign-in is refused.

    Args:
        service (UserAuthService): Holds the rule.
        session (AsyncSession): The session the link was spent on.
        user (BaseUserModel): The account behind the link.

    Raises:
        ForbiddenException: ``exceptions.email_not_verified``, after the commit.
    """
    try:
        service.require_verified_login(user)
    except ForbiddenException:
        await session.commit()
        raise


__all__: list[str] = [
    "require_verified_after_link",
    "throttled_login",
    "throttled_password_check",
]
