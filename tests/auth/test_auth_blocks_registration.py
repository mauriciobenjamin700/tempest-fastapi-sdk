"""Tests for ``blocks=`` registration in auth and auth-pages routers."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.auth import (
    UserAuthService,
    make_auth_pages_router,
    make_auth_router,
)
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.sessions import (
    MemorySessionStore,
    SessionAuth,
)
from tempest_fastapi_sdk.settings.mixins import (
    AuthSettings,
    JWTSettings,
    SessionSettings,
)
from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    BlockKeyKindEnum,
    BlockRegistry,
    InMemoryThrottleBackend,
)


class AuthBlocksUser(BaseUserModel):
    """User model for auth block-registration tests."""

    __tablename__ = "auth_blocks_users"


AuthBlocksToken = make_user_token_model(
    user_table="auth_blocks_users",
    tablename="auth_blocks_tokens",
    class_name="AuthBlocksToken",
)


def _make_service() -> UserAuthService:
    """Build a minimal ``UserAuthService`` with MFA disabled and signup enabled."""
    auth_settings = AuthSettings(
        AUTH_MFA_ENABLED=False,
        AUTH_SIGNUP_ENABLED=True,
        AUTH_AUTO_ACTIVATE=True,
        AUTH_EMAIL_RECOVERY_ENABLED=False,
        AUTH_COOKIE_SECURE=False,
    )
    return UserAuthService(
        user_model=AuthBlocksUser,
        token_model=AuthBlocksToken,
        auth_settings=auth_settings,
        jwt_settings=JWTSettings(JWT_SECRET="z" * 48),
        email=None,
    )


async def test_auth_router_registers_active_throttles_and_respects_disabled() -> None:
    """``make_auth_router`` registers only active throttles with exact prefixes."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    try:

        async def get_session() -> AsyncIterator[AsyncSession]:
            async with db.get_session_context() as session:
                yield session

        registry = BlockRegistry()
        ip_throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=1, window_seconds=900
        )
        signup_throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=1, window_seconds=900
        )
        app = FastAPI()
        app.include_router(
            make_auth_router(
                _make_service(),
                session_factory=get_session,
                login_ip_throttle=ip_throttle,
                signup_throttle=signup_throttle,
                trusted_ip_header="x-real-ip",
                blocks=registry,
            )
        )
        reports = {report.name: report for report in await registry.blocked()}
        assert set(reports) == {
            "auth-login",
            "auth-login-ip",
            "auth-mfa",
            "auth-signup",
        }
        assert reports["auth-login"].kind is BlockKeyKindEnum.IDENTIFIER
        assert reports["auth-login-ip"].kind is BlockKeyKindEnum.IP
        assert reports["auth-mfa"].kind is BlockKeyKindEnum.ACCOUNT
        assert reports["auth-signup"].kind is BlockKeyKindEnum.IP

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await client.post(
                "/auth/login",
                json={"email": "nobody@example.com", "password": "wrong"},
                headers={"x-real-ip": "203.0.113.4"},
            )
            second = await client.post(
                "/auth/login",
                json={"email": "nobody@example.com", "password": "wrong"},
                headers={"x-real-ip": "203.0.113.4"},
            )
            assert first.status_code == 401
            assert second.status_code == 429

        reports = {report.name: report for report in await registry.blocked()}
        assert [item.key for item in reports["auth-login-ip"].keys] == [
            "login-ip:203.0.113.4"
        ]
        assert await registry.release("auth-login-ip", "login-ip:203.0.113.4") is True

        disabled_registry = BlockRegistry()
        make_auth_router(
            _make_service(),
            session_factory=get_session,
            login_throttle=False,
            blocks=disabled_registry,
        )
        disabled_reports = {
            report.name: report for report in await disabled_registry.blocked()
        }
        assert set(disabled_reports) == {"auth-mfa"}
    finally:
        await db.disconnect()


async def test_auth_pages_router_registers_all_throttles_with_page_prefixes() -> None:
    """``make_auth_pages_router`` registers login, MFA, signup and activation."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    try:

        async def get_session() -> AsyncIterator[AsyncSession]:
            async with db.get_session_context() as session:
                yield session

        session_auth = SessionAuth(
            store=MemorySessionStore(),
            settings=SessionSettings(SESSION_COOKIE_SECURE=False),
            user_model=AuthBlocksUser,
        )
        shared_backend = InMemoryThrottleBackend()
        login_ip = AttemptThrottle(shared_backend, max_attempts=1, window_seconds=900)
        signup = AttemptThrottle(shared_backend, max_attempts=1, window_seconds=900)
        activation = AttemptThrottle(shared_backend, max_attempts=1, window_seconds=900)

        registry = BlockRegistry()
        make_auth_pages_router(
            _make_service(),
            get_session,
            session_auth=session_auth,
            login_ip_throttle=login_ip,
            signup_throttle=signup,
            activation_throttle=activation,
            blocks=registry,
        )

        await signup.hit("signup-page:192.0.2.1")
        await activation.hit("activation-page:192.0.2.2")
        await login_ip.hit("login-ip:192.0.2.3")

        reports = {report.name: report for report in await registry.blocked()}
        assert set(reports) == {
            "auth-pages-login",
            "auth-pages-login-ip",
            "auth-pages-mfa",
            "auth-pages-signup",
            "auth-pages-activation",
        }
        assert [item.key for item in reports["auth-pages-signup"].keys] == [
            "signup-page:192.0.2.1"
        ]
        assert [item.key for item in reports["auth-pages-activation"].keys] == [
            "activation-page:192.0.2.2"
        ]
        assert [item.key for item in reports["auth-pages-login-ip"].keys] == [
            "login-ip:192.0.2.3"
        ]
    finally:
        await db.disconnect()
