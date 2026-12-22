"""Enrolling TOTP asks for the password, not just an access token.

``POST /auth/mfa/enroll`` and ``POST /auth/mfa/confirm`` depended on the
bearer token alone. Whoever held a leaked password-only access token
enrolled a secret they controlled and confirmed it: ``/mfa/confirm``
revoked the owner's sessions, handed the holder a refreshable pair stamped
``amr=["pwd", "otp"]``, and the owner's next login waited for a code only
the holder had. ``/mfa/enroll`` now re-checks the password
(:meth:`UserAuthService.reauthenticate`) before it stages a secret, as
``/auth/webauthn/register/begin`` does, unless
``AUTH_MFA_ENROLL_REQUIRES_PASSWORD=False``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pyotp
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tests.auth.mfa_world import _MfaRecoveryCode, _MfaUser, _MfaUserToken

PASSWORD: str = "strong-pass-12-chars"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session over a fresh in-memory database.

    Yields:
        AsyncSession: The session every request of a test shares.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


def _service(**overrides: Any) -> UserAuthService:
    """Build the auth service with MFA on.

    Args:
        **overrides (Any): ``AuthSettings`` field overrides.

    Returns:
        UserAuthService: The configured service.
    """
    auth = AuthSettings(
        _env_file=None,
        AUTH_AUTO_ACTIVATE=True,
        AUTH_MFA_ENABLED=True,
        AUTH_MFA_ISSUER="Tempest Test",
        **overrides,
    )
    return UserAuthService(
        user_model=_MfaUser,
        token_model=_MfaUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
    )


def _client(service: UserAuthService, session: AsyncSession) -> AsyncClient:
    """Mount the auth router on a throwaway app.

    Args:
        service (UserAuthService): The auth service.
        session (AsyncSession): The session every request shares.

    Returns:
        AsyncClient: A client bound to the app over ASGI.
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
        )
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _login(client: AsyncClient, email: str) -> dict[str, str]:
    """Create an account and log in with the password alone.

    Args:
        client (AsyncClient): Client bound to the test app.
        email (str): Login of the new account.

    Returns:
        dict[str, str]: The bearer header of the password-only session.
    """
    signup = await client.post(
        "/auth/signup", json={"email": email, "password": PASSWORD}
    )
    assert signup.status_code in (200, 201), signup.text
    login = await client.post(
        "/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


class TestTheTokenAloneDoesNotEnroll:
    """The finding: a stolen access token enrolled the holder's factor."""

    @pytest.mark.parametrize(
        ("body", "detail"),
        [
            pytest.param(None, "current password is required", id="no-body"),
            pytest.param({}, "current password is required", id="no-password"),
            pytest.param(
                {"current_password": "not-the-password-1"},
                "current password is incorrect",
                id="wrong",
            ),
        ],
    )
    async def test_enroll_is_refused(
        self, session: AsyncSession, body: dict[str, str] | None, detail: str
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            bearer = await _login(client, "victim@example.com")
            enrolled = await client.post("/auth/mfa/enroll", headers=bearer, json=body)
            relogin = await client.post(
                "/auth/login",
                json={"email": "victim@example.com", "password": PASSWORD},
            )
        assert enrolled.status_code == 401, enrolled.text
        assert enrolled.json() == {
            "detail": detail,
            "code": "UNAUTHORIZED",
            "details": {},
        }
        assert relogin.json()["mfa_required"] is False
        assert relogin.json()["access_token"]

    async def test_confirm_without_a_staged_secret_mints_nothing(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            bearer = await _login(client, "victim@example.com")
            await client.post("/auth/mfa/enroll", headers=bearer)
            confirmed = await client.post(
                "/auth/mfa/confirm", headers=bearer, json={"code": "123456"}
            )
        assert confirmed.status_code == 422, confirmed.text
        assert "refresh_token" not in confirmed.json()


class TestThePasswordEnrolls:
    """The owner, who knows the password, enrolls as before."""

    async def test_password_then_confirm(self, session: AsyncSession) -> None:
        service = _service()
        async with _client(service, session) as client:
            bearer = await _login(client, "owner@example.com")
            enrolled = await client.post(
                "/auth/mfa/enroll",
                headers=bearer,
                json={"current_password": PASSWORD},
            )
            assert enrolled.status_code == 200, enrolled.text
            confirmed = await client.post(
                "/auth/mfa/confirm",
                headers=bearer,
                json={"code": pyotp.TOTP(enrolled.json()["secret"]).now()},
            )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["refresh_token"]

    async def test_an_active_factor_still_answers_409(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            bearer = await _login(client, "owner@example.com")
            enrolled = await client.post(
                "/auth/mfa/enroll",
                headers=bearer,
                json={"current_password": PASSWORD},
            )
            confirmed = await client.post(
                "/auth/mfa/confirm",
                headers=bearer,
                json={"code": pyotp.TOTP(enrolled.json()["secret"]).now()},
            )
            again = await client.post(
                "/auth/mfa/enroll",
                headers=bearer,
                json={"current_password": PASSWORD},
            )
        assert confirmed.status_code == 200, confirmed.text
        assert again.status_code == 409, again.text
        assert again.json()["code"] == "MFA_ALREADY_ENROLLED"


class TestOptOut:
    """``AUTH_MFA_ENROLL_REQUIRES_PASSWORD=False`` keeps the token-only route."""

    async def test_token_alone_enrolls(self, session: AsyncSession) -> None:
        service = _service(AUTH_MFA_ENROLL_REQUIRES_PASSWORD=False)
        async with _client(service, session) as client:
            bearer = await _login(client, "owner@example.com")
            enrolled = await client.post("/auth/mfa/enroll", headers=bearer)
        assert enrolled.status_code == 200, enrolled.text
        assert enrolled.json()["secret"]
