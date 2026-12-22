"""An account deleted with ``SoftDeleteMixin.mark_deleted()`` cannot authenticate.

``mark_deleted()`` stamps ``deleted_at`` and leaves ``is_active`` alone, and
the database recipe presents it as one of two ways to delete. Every SDK
principal reader used to check ``is_active`` only, so the deleted account
kept logging in, refreshing its tokens and passing ``require_active``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.admin import AdminAuthError, UserModelAuthBackend
from tempest_fastapi_sdk.auth import UserAuthService, guards
from tempest_fastapi_sdk.db import BaseUserModel, SoftDeleteMixin, make_user_token_model
from tempest_fastapi_sdk.exceptions import ForbiddenException, UnauthorizedException
from tempest_fastapi_sdk.sessions import MemorySessionStore, SessionAuth
from tempest_fastapi_sdk.settings import AuthSettings, JWTSettings, SessionSettings

PASSWORD: str = "strong-pass-12-chars"
"""Password of the account under test."""


class _SoftDeleteUser(SoftDeleteMixin, BaseUserModel):
    """User model with ``deleted_at``, as the README shows."""

    __tablename__ = "soft_deleted_account_users"


_SoftDeleteToken = make_user_token_model(
    user_table="soft_deleted_account_users",
    tablename="soft_deleted_account_tokens",
    class_name="SoftDeleteAccountToken",
)


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session over an in-memory SQLite database.

    Yields:
        AsyncSession: The session.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            BaseModel.metadata.create_all,
            tables=[_SoftDeleteUser.__table__, _SoftDeleteToken.__table__],
        )
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


def _service() -> UserAuthService:
    """Build the auth service over the soft-delete model.

    Returns:
        UserAuthService: The service.
    """
    return UserAuthService(
        user_model=_SoftDeleteUser,
        token_model=_SoftDeleteToken,
        auth_settings=AuthSettings(),
        jwt_settings=JWTSettings(JWT_SECRET="x" * 32),
    )


async def _deleted_user(session: AsyncSession) -> _SoftDeleteUser:
    """Insert an active account, then delete it with ``mark_deleted``.

    Args:
        session (AsyncSession): The DB session.

    Returns:
        _SoftDeleteUser: The row, ``is_active`` still ``True``.
    """
    user = _SoftDeleteUser(email="gone@example.com", is_active=True, is_admin=True)
    user.set_password(PASSWORD, rounds=4)
    session.add(user)
    await session.flush()
    user.mark_deleted()
    await session.flush()
    assert user.is_active
    return user


class TestSoftDeletedAccount:
    async def test_login_is_refused(self, session: AsyncSession) -> None:
        await _deleted_user(session)
        with pytest.raises(UnauthorizedException):
            await _service().login(session, email="gone@example.com", password=PASSWORD)

    async def test_refresh_is_refused(self, session: AsyncSession) -> None:
        service = _service()
        user = _SoftDeleteUser(email="gone@example.com", is_active=True)
        user.set_password(PASSWORD, rounds=4)
        session.add(user)
        await session.flush()
        _, refresh = service.issue_jwt_pair(user)
        user.mark_deleted()
        await session.flush()
        with pytest.raises(ForbiddenException):
            await service.refresh_tokens(session, refresh_token=refresh)

    async def test_require_active_refuses(self, session: AsyncSession) -> None:
        user = await _deleted_user(session)
        with pytest.raises(ForbiddenException):
            guards.require_active(user)

    async def test_session_auth_refuses(self, session: AsyncSession) -> None:
        await _deleted_user(session)
        auth = SessionAuth(
            user_model=_SoftDeleteUser,
            store=MemorySessionStore(),
            settings=SessionSettings(),
        )
        with pytest.raises(UnauthorizedException):
            await auth.authenticate(
                session, email="gone@example.com", password=PASSWORD
            )

    async def test_admin_login_refuses(self, session: AsyncSession) -> None:
        user = await _deleted_user(session)
        backend = UserModelAuthBackend(_SoftDeleteUser)
        with pytest.raises(AdminAuthError):
            await backend.authenticate(
                session, identifier="gone@example.com", password=PASSWORD
            )
        assert await backend.load_principal(session, str(user.id)) is None

    async def test_restored_account_logs_in_again(self, session: AsyncSession) -> None:
        user = await _deleted_user(session)
        user.mark_restored()
        await session.flush()
        logged = await _service().login(
            session,
            email="gone@example.com",
            password=PASSWORD,
        )
        assert logged.id == user.id
