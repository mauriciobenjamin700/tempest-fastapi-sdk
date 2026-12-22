"""An impersonated session cannot change how the account signs in.

``make_jwt_impersonation_handler`` signs a 15-minute access token with
``act = {"sub": <operator>}`` and no ``amr``. No route of
``make_auth_router`` read ``act``, so an operator holding that token
enrolled a TOTP secret of their own on the account and confirmed it:
``/mfa/confirm`` answered with a refreshable pair stamped
``amr=["pwd", "otp"]`` and **without** ``act`` — the impersonation
outlived its TTL, lost its attribution and passed MFA-required gates.

Every route that adds, replaces or removes a way into the account now
refuses a token carrying ``act`` with ``403 IMPERSONATED_SESSION``, before
any state changes; the routes that only read keep accepting it.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.admin import make_jwt_impersonation_handler
from tempest_fastapi_sdk.auth import (
    MemoryWebAuthnChallengeStore,
    UserAuthService,
    WebAuthnService,
    make_auth_router,
)
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    MFAMixin,
    make_user_recovery_code_model,
    make_user_token_model,
    make_web_authn_credential_model,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tests.auth import oauth_login_world

PASSWORD: str = "strong-pass-12-chars"


class _ImpUser(MFAMixin, BaseUserModel):
    __tablename__ = "impersonation_guard_users"


_ImpToken = make_user_token_model(
    user_table="impersonation_guard_users",
    tablename="impersonation_guard_user_tokens",
    class_name="_ImpToken",
)
_ImpRecoveryCode = make_user_recovery_code_model(
    user_table="impersonation_guard_users",
    tablename="impersonation_guard_recovery_codes",
    class_name="_ImpRecoveryCode",
)
_ImpCredential = make_web_authn_credential_model(
    user_table="impersonation_guard_users",
    tablename="impersonation_guard_credentials",
    class_name="_ImpCredential",
)


class _Operator:
    """The signed-in admin, as the impersonation handler sees it."""

    id: str = "operator-7"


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


def _impersonation_header(service: UserAuthService, target: Any) -> dict[str, str]:
    """Sign the operator's impersonation token for ``target``.

    Args:
        service (UserAuthService): The service whose JWT helper the app
            verifies access tokens with.
        target (Any): The impersonated account.

    Returns:
        dict[str, str]: The bearer header carrying the token.
    """
    handler = make_jwt_impersonation_handler(
        service.jwt, redirect_url="https://app.test/imp#token={token}"
    )
    url = handler(_Operator(), target)
    token = urlparse(url).fragment.removeprefix("token=")
    return {"Authorization": f"Bearer {token}"}


def _services() -> tuple[UserAuthService, WebAuthnService]:
    """Build the auth service with MFA and WebAuthn on.

    Returns:
        tuple[UserAuthService, WebAuthnService]: The pair.
    """
    auth = AuthSettings(
        _env_file=None,
        AUTH_AUTO_ACTIVATE=True,
        AUTH_RETURN_TOKEN_IN_RESPONSE=True,
        AUTH_MFA_ENABLED=True,
        AUTH_WEBAUTHN_ENABLED=True,
        AUTH_WEBAUTHN_RP_ID="example.com",
    )
    service = UserAuthService(
        user_model=_ImpUser,
        token_model=_ImpToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
    )
    webauthn = WebAuthnService(
        user_model=_ImpUser,
        credential_model=_ImpCredential,
        auth_settings=auth,
        challenge_store=MemoryWebAuthnChallengeStore(),
    )
    return service, webauthn


def _client(
    service: UserAuthService,
    webauthn: WebAuthnService,
    session: AsyncSession,
) -> AsyncClient:
    """Mount the auth router on a throwaway app.

    Args:
        service (UserAuthService): The auth service.
        webauthn (WebAuthnService): The WebAuthn service.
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
            recovery_code_model=_ImpRecoveryCode,
            webauthn=webauthn,
        )
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


_REFUSED_ROUTES: list[tuple[str, dict[str, Any]]] = [
    ("/auth/mfa/enroll", {"current_password": PASSWORD}),
    ("/auth/mfa/confirm", {"code": "123456"}),
    ("/auth/mfa/disable", {"password": PASSWORD, "code": "123456"}),
    ("/auth/webauthn/register/begin", {"current_password": PASSWORD}),
    (
        "/auth/webauthn/register/complete",
        {"challenge_id": "x", "credential": {}},
    ),
    ("/auth/webauthn/credentials/delete", {"credential_id": "AAAA"}),
    (
        "/auth/password-change",
        {"current_password": PASSWORD, "new_password": "An0ther-pass-12!"},
    ),
    (
        "/auth/email-change/request",
        {"current_password": PASSWORD, "new_email": "op@example.com"},
    ),
]


class TestCredentialRoutesRefuseImpersonation:
    """Each route answers 403 even with every other proof in hand."""

    @pytest.mark.parametrize(
        ("path", "body"),
        [pytest.param(path, body, id=path) for path, body in _REFUSED_ROUTES],
    )
    async def test_refused(
        self, session: AsyncSession, path: str, body: dict[str, Any]
    ) -> None:
        service, webauthn = _services()
        victim, _ = await service.signup(
            session, email="victim@example.com", password=PASSWORD
        )
        await session.commit()
        headers = _impersonation_header(service, victim)
        async with _client(service, webauthn, session) as client:
            response = await client.post(path, headers=headers, json=body)
        assert response.status_code == 403, response.text
        assert response.json() == {
            "detail": "An impersonated session cannot change how the account signs in",
            "code": "IMPERSONATED_SESSION",
            "details": {},
        }

    async def test_enroll_then_confirm_mints_no_pair(
        self, session: AsyncSession
    ) -> None:
        """The audit's exact chain: nothing is staged, nothing is minted."""
        service, webauthn = _services()
        victim, _ = await service.signup(
            session, email="victim@example.com", password=PASSWORD
        )
        await session.commit()
        headers = _impersonation_header(service, victim)
        async with _client(service, webauthn, session) as client:
            enrolled = await client.post("/auth/mfa/enroll", headers=headers)
            confirmed = await client.post(
                "/auth/mfa/confirm", headers=headers, json={"code": "123456"}
            )
            me = await client.get("/auth/me", headers=headers)
        assert enrolled.status_code == 403, enrolled.text
        assert confirmed.status_code == 403, confirmed.text
        assert "refresh_token" not in confirmed.json()
        assert me.status_code == 200, me.text
        secret = await session.scalar(
            select(_ImpUser.totp_secret).where(_ImpUser.email == "victim@example.com")
        )
        assert secret is None
        credentials = await session.scalar(
            select(func.count()).select_from(_ImpCredential)
        )
        assert credentials == 0

    async def test_the_users_own_token_still_enrolls(
        self, session: AsyncSession
    ) -> None:
        service, webauthn = _services()
        victim, _ = await service.signup(
            session, email="victim@example.com", password=PASSWORD
        )
        access, _ = await service.issue_token_pair(session, victim)
        await session.commit()
        async with _client(service, webauthn, session) as client:
            enrolled = await client.post(
                "/auth/mfa/enroll",
                headers={"Authorization": f"Bearer {access}"},
                json={"current_password": PASSWORD},
            )
        assert enrolled.status_code == 200, enrolled.text


class TestOAuthUnlinkRefusesImpersonation:
    """Detaching a provider removes a way in, so it is refused too."""

    async def test_refused(self, session: AsyncSession) -> None:
        service = oauth_login_world._service()
        victim, _ = await service.signup(
            session,
            email="victim@example.com",
            password=oauth_login_world._PASSWORD,
        )
        await session.commit()
        headers = _impersonation_header(service, victim)
        async with oauth_login_world._client(service, session) as client:
            response = await client.post(
                "/auth/oauth/accounts/unlink",
                headers=headers,
                json={"provider": "google"},
            )
        assert response.status_code == 403, response.text
