"""Models and helpers of the TOTP MFA tests.

Shared by the test modules split out of ``test_mfa.py`` (#1064). Not a
test module itself: the models register their tables once per process,
whichever split module the worker imports first.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from typing import Any

import pyotp
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
)

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    MFAMixin,
    make_user_recovery_code_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import AttemptThrottle


class _MfaUser(MFAMixin, BaseUserModel):
    __tablename__ = "mfa_test_users"


_MfaUserToken = make_user_token_model(
    user_table="mfa_test_users",
    tablename="mfa_test_user_tokens",
    class_name="_MfaUserToken",
)


_MfaRecoveryCode = make_user_recovery_code_model(
    user_table="mfa_test_users",
    tablename="mfa_test_recovery_codes",
    class_name="_MfaRecoveryCode",
)


def _service(*, mfa_enabled: bool = True) -> UserAuthService:
    auth = AuthSettings(
        AUTH_AUTO_ACTIVATE=True,
        AUTH_MFA_ENABLED=mfa_enabled,
        AUTH_MFA_ISSUER="Tempest Test",
    )
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_MfaUser,
        token_model=_MfaUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=None,
    )


async def _make_user(
    service: UserAuthService,
    session: AsyncSession,
    *,
    email: str = "mfa@a.com",
    password: str = "strong-pass-12-chars",
) -> Any:
    user, _ = await service.signup(session, email=email, password=password)
    await session.commit()
    return user


def _next_code(secret: str) -> str:
    """Return the code of the step after the current one.

    A TOTP step is accepted once, so a test that already spent the
    current code on ``mfa_confirm`` proves the next factor with the
    following step, which the default drift window (``1``) accepts.

    Args:
        secret (str): The enrolled Base32 secret.

    Returns:
        str: The 6-digit code for ``now + 30s``.
    """
    return pyotp.TOTP(secret).at(int(time.time()) + 30)


def _wrong_code(secret: str) -> str:
    """Return a 6-digit code that no step in the default window produces.

    Args:
        secret (str): The enrolled Base32 secret.

    Returns:
        str: A code guaranteed wrong for ``window=1`` right now.
    """
    totp = pyotp.TOTP(secret)
    now = int(time.time())
    live = {totp.at(now + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(f"{n:06d}" for n in range(1_000_000) if f"{n:06d}" not in live)


async def _enrolled(
    service: UserAuthService,
    session: AsyncSession,
    *,
    email: str = "mfa@a.com",
) -> tuple[Any, str]:
    """Create a user with MFA confirmed and committed.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The test session.
        email (str): Login of the new user.

    Returns:
        tuple[Any, str]: The user and its TOTP secret. The current step
        is already spent by the confirm.
    """
    user = await _make_user(service, session, email=email)
    secret, _, _ = await service.mfa_enroll(
        session,
        user=user,
        recovery_code_model=_MfaRecoveryCode,
    )
    await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
    await session.commit()
    return user, secret


def _router_app(
    service: UserAuthService,
    session: AsyncSession,
    *,
    mfa_throttle: AttemptThrottle | None = None,
) -> FastAPI:
    """Mount the bundled router over the shared test session.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): Session every request reuses.
        mfa_throttle (AttemptThrottle | None): Forwarded to the factory.

    Returns:
        FastAPI: The app with exception handlers registered.
    """

    async def _factory() -> AsyncIterator[AsyncSession]:
        yield session

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_auth_router(
            service,
            session_factory=_factory,
            recovery_code_model=_MfaRecoveryCode,
            mfa_throttle=mfa_throttle,
        )
    )
    return app


async def _mfa_token(client: AsyncClient, email: str) -> str:
    """Run step 1 of the login and return the ``mfa_token``.

    Args:
        client (AsyncClient): Client bound to the test app.
        email (str): Login of the enrolled user.

    Returns:
        str: A freshly minted ``mfa_token``.
    """
    r = await client.post(
        "/auth/login",
        json={"email": email, "password": "strong-pass-12-chars"},
    )
    assert r.status_code == 200, r.text
    token: str = r.json()["mfa_token"]
    return token
