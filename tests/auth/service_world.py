"""Models, fakes and service factories of the ``UserAuthService`` tests.

Shared by the test modules split out of ``test_service.py`` (#1064). Not a
test module itself: the models register their tables once per process,
whichever split module the worker imports first.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings


class _TestUser(BaseUserModel):
    __tablename__ = "auth_test_users"


_TestUserToken = make_user_token_model(
    user_table="auth_test_users",
    tablename="auth_test_user_tokens",
    class_name="_TestUserToken",
)


class _NamedUser(BaseUserModel):
    """User model that exposes a ``name`` column (signup writes it)."""

    __tablename__ = "auth_named_users"

    name: Mapped[str | None] = mapped_column(default=None)


_NamedUserToken = make_user_token_model(
    user_table="auth_named_users",
    tablename="auth_named_user_tokens",
    class_name="_NamedUserToken",
)


class _FakeEmail:
    """Minimal stand-in for ``EmailUtils`` that records what it sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.renders: list[tuple[str, str | None]] = []
        self.bodies: list[str] = []

    def render_template(
        self,
        template: str,
        context: dict[str, Any],
        *,
        locale: str | None = None,
    ) -> str:
        """Return deterministic HTML so the send path can be asserted."""
        self.renders.append((template, locale))
        return f"<html>{template}</html>"

    async def send(
        self,
        to: str,
        subject: str,
        body: str,
        *,
        html: str | None = None,
    ) -> None:
        """Record the recipient + subject instead of hitting SMTP."""
        self.sent.append((to, subject))
        self.bodies.append(body)


def _service(
    *,
    auto_activate: bool = False,
    return_token: bool = True,
    email: Any = None,
) -> UserAuthService:
    auth = AuthSettings(
        AUTH_AUTO_ACTIVATE=auto_activate,
        AUTH_RETURN_TOKEN_IN_RESPONSE=return_token,
    )
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_TestUser,
        token_model=_TestUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=email,
    )


def _service_minlen(minlen: int) -> UserAuthService:
    auth = AuthSettings(
        AUTH_AUTO_ACTIVATE=True,
        AUTH_PASSWORD_MIN_LENGTH=minlen,
    )
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_TestUser,
        token_model=_TestUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=None,
    )


def _service_complexity(minlen: int = 12) -> UserAuthService:
    auth = AuthSettings(
        AUTH_AUTO_ACTIVATE=True,
        AUTH_PASSWORD_MIN_LENGTH=minlen,
        AUTH_PASSWORD_REQUIRE_COMPLEXITY=True,
    )
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_TestUser,
        token_model=_TestUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=None,
    )


def _backend_service(
    *,
    auto_activate: bool = False,
    return_token: bool = True,
    login_url: str | None = "https://app.example.com/login",
) -> UserAuthService:
    auth = AuthSettings(
        AUTH_AUTO_ACTIVATE=auto_activate,
        AUTH_RETURN_TOKEN_IN_RESPONSE=return_token,
        AUTH_BACKEND_LINKS=True,
        AUTH_LOGIN_URL=login_url,
        # Pin the page language so the English assertions below stay
        # valid now that the default locale is pt-BR (see test_locale.py
        # for the pt-BR + Accept-Language negotiation coverage).
        AUTH_DEFAULT_LOCALE="en-US",
    )
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_TestUser,
        token_model=_TestUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=None,
    )


def _named_service(*, email: Any = None, return_token: bool = True) -> UserAuthService:
    auth = AuthSettings(AUTH_RETURN_TOKEN_IN_RESPONSE=return_token)
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    return UserAuthService(
        user_model=_NamedUser,
        token_model=_NamedUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
        email=email,
    )


async def _db_service() -> tuple[AsyncDatabaseManager, UserAuthService]:
    """Build a db-backed service sharing an in-memory SQLite schema."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    auth = AuthSettings(AUTH_RETURN_TOKEN_IN_RESPONSE=True)
    jwt = JWTSettings(JWT_SECRET="x" * 32)
    service = UserAuthService(
        db=db,
        user_model=_TestUser,
        token_model=_TestUserToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=jwt,
    )
    return db, service
