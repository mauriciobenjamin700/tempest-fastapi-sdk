"""The JSON session login applies the auth routers' login policy.

``make_session_router``'s ``POST /login`` writes the same cookie, into the
same store, as ``make_auth_pages_router``. Before this, it checked only the
password: an account with an active second factor got a full session from
the password alone (the pages send it to ``/login/mfa`` instead), every
session it opened carried ``amr=[]``, and it had no login budget, so the
pages' per-e-mail limit could be sidestepped by guessing here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.db import BaseUserModel, MFAMixin
from tempest_fastapi_sdk.sessions import (
    MemorySessionStore,
    SessionAuth,
    make_session_router,
)
from tempest_fastapi_sdk.settings import SessionSettings
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import hash_opaque_token
from tempest_fastapi_sdk.utils.password import PasswordUtils

PASSWORD: str = "strong-pass-12-chars"
"""Password of every account in these tests."""


class _PolicyUser(MFAMixin, BaseUserModel):
    """User model with the MFA columns, as the auth pages require."""

    __tablename__ = "session_login_policy_users"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session over an in-memory SQLite database.

    Yields:
        AsyncSession: The session.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


async def _user(session: AsyncSession, *, mfa: bool) -> _PolicyUser:
    """Insert an active account, optionally with a confirmed TOTP.

    Args:
        session (AsyncSession): The DB session.
        mfa (bool): Whether the account finished MFA enrollment.

    Returns:
        _PolicyUser: The committed row.
    """
    user = _PolicyUser(email="victim@example.com", is_active=True)
    user.hashed_password = PasswordUtils().hash(PASSWORD)
    if mfa:
        user.totp_enabled_at = utcnow()
    session.add(user)
    await session.commit()
    return user


def _app(
    session: AsyncSession,
    store: MemorySessionStore,
    **router_kwargs: object,
) -> FastAPI:
    """Mount ``make_session_router`` over ``session``.

    Args:
        session (AsyncSession): The DB session every request shares.
        store (MemorySessionStore): The session store.
        **router_kwargs (object): Passthrough to ``make_session_router``.

    Returns:
        FastAPI: The application.
    """

    async def factory() -> AsyncIterator[AsyncSession]:
        """Yield the shared session.

        Yields:
            AsyncSession: The session.
        """
        yield session

    auth = SessionAuth(
        user_model=_PolicyUser,
        store=store,
        settings=SessionSettings(SESSION_COOKIE_SECURE=False),
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_session_router(auth, session_factory=factory, **router_kwargs)  # type: ignore[arg-type]
    )
    return app


async def _post_login(app: FastAPI, password: str) -> tuple[int, str, str]:
    """Send one ``POST /auth/session/login``.

    Args:
        app (FastAPI): The application.
        password (str): The password to try.

    Returns:
        tuple[int, str, str]: Status, body text and ``Set-Cookie``.
    """
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        response = await c.post(
            "/auth/session/login",
            json={"email": "victim@example.com", "password": password},
        )
    return response.status_code, response.text, response.headers.get("set-cookie", "")


class TestMFAEnrolledAccount:
    async def test_password_alone_opens_no_session(self, session: AsyncSession) -> None:
        await _user(session, mfa=True)
        store = MemorySessionStore()
        status_code, body, cookie = await _post_login(_app(session, store), PASSWORD)
        assert status_code == 403, body
        assert "MFA_REQUIRED" in body
        assert "tempest_session" not in cookie

    async def test_wrong_password_does_not_reveal_enrollment(
        self,
        session: AsyncSession,
    ) -> None:
        await _user(session, mfa=True)
        status_code, body, _ = await _post_login(
            _app(session, MemorySessionStore()),
            "wrong-password-123",
        )
        assert status_code == 401, body
        assert "MFA_REQUIRED" not in body

    async def test_custom_policy_can_waive_the_factor(
        self,
        session: AsyncSession,
    ) -> None:
        never: Callable[[BaseUserModel], bool] = lambda _user: False  # noqa: E731
        await _user(session, mfa=True)
        status_code, body, cookie = await _post_login(
            _app(session, MemorySessionStore(), is_mfa_enrolled=never),
            PASSWORD,
        )
        assert status_code == 200, body
        assert "tempest_session" in cookie


class TestPasswordSession:
    async def test_session_records_pwd_amr(self, session: AsyncSession) -> None:
        await _user(session, mfa=False)
        store = MemorySessionStore()
        status_code, body, cookie = await _post_login(_app(session, store), PASSWORD)
        assert status_code == 200, body
        plaintext = cookie.split("tempest_session=", 1)[1].split(";", 1)[0]
        stored = await store.get(hash_opaque_token(plaintext))
        assert stored is not None
        assert stored.amr == ["pwd"]


class TestLoginBudget:
    async def test_sixth_wrong_password_is_throttled(
        self,
        session: AsyncSession,
    ) -> None:
        await _user(session, mfa=False)
        app = _app(session, MemorySessionStore())
        statuses = [(await _post_login(app, "wrong-password-123"))[0] for _ in range(6)]
        assert statuses == [401, 401, 401, 401, 401, 429]
        status_code, _, cookie = await _post_login(app, PASSWORD)
        assert status_code == 429
        assert "tempest_session" not in cookie
