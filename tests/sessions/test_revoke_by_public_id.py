"""``DELETE /auth/session/{id}`` matches the whole public id, not a prefix (#1007).

``SessionAuth.revoke_by_public_id`` revoked the first session whose hash
*started with* the path parameter, and the router cleared the caller's
cookie when the caller's hash started with it too. ``DELETE
/auth/session/3`` therefore revoked the oldest session whose hash began with
``3`` and, when the caller's hash also began with ``3``, logged the caller
out of a session that was still alive.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import (
    BaseModel,
    NotFoundException,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.sessions import (
    MemorySessionStore,
    Session,
    SessionAuth,
    SessionMiddleware,
    make_session_router,
)
from tempest_fastapi_sdk.settings import SessionSettings
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.password import PasswordUtils

EMAIL: str = "ana@example.com"
PASSWORD: str = "strong-pass-12-chars"


class _RevokeUser(BaseUserModel):
    """User model for the public-id revocation tests."""

    __tablename__ = "revoke_public_id_users"


@pytest.fixture
async def stack() -> AsyncIterator[tuple[AsyncClient, MemorySessionStore, Session]]:
    """Log a user in and plant a second, older session sharing the hash's first char.

    Yields:
        tuple[AsyncClient, MemorySessionStore, Session]: The logged-in
        client, the store, and the planted session (not the caller's).
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        user = _RevokeUser(email=EMAIL, is_active=True)
        user.hashed_password = PasswordUtils().hash(PASSWORD)
        db.add(user)
        await db.commit()

    async def sessions() -> AsyncIterator[AsyncSession]:
        async with factory() as db:
            yield db

    store = MemorySessionStore()
    auth = SessionAuth(
        user_model=_RevokeUser,
        store=store,
        settings=SessionSettings(
            SESSION_TTL_SECONDS=600,
            SESSION_COOKIE_SECURE=False,
        ),
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.add_middleware(SessionMiddleware, session_auth=auth, settings=auth.settings)
    app.include_router(make_session_router(auth, session_factory=sessions))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://t"
    ) as http:
        login = await http.post(
            "/auth/session/login", json={"email": EMAIL, "password": PASSWORD}
        )
        assert login.status_code == 200, login.text
        (caller,) = await store.list_by_user(user.id)
        other_char = "0" if caller.session_id[1] != "0" else "1"
        now = utcnow()
        planted = Session(
            session_id=caller.session_id[0] + other_char * 63,
            user_id=user.id,
            created_at=now - timedelta(seconds=60),
            expires_at=now + timedelta(seconds=600),
            last_seen_at=now,
            ip=None,
            user_agent=None,
            data={},
        )
        await store.set(planted)
        yield http, store, planted
    await engine.dispose()


async def _live_ids(store: MemorySessionStore, planted: Session) -> set[str]:
    """Return the hashes of the planted user's live sessions.

    Args:
        store (MemorySessionStore): The session store.
        planted (Session): Any session of the user.

    Returns:
        set[str]: The live session hashes.
    """
    return {s.session_id for s in await store.list_by_user(planted.user_id)}


class TestPrefixIsNotAMatch:
    """A partial id revokes nothing and clears no cookie."""

    async def test_one_char_prefix_is_not_found(
        self, stack: tuple[AsyncClient, MemorySessionStore, Session]
    ) -> None:
        http, store, planted = stack
        before = await _live_ids(store, planted)
        response = await http.delete(f"/auth/session/{planted.session_id[0]}")
        assert response.status_code == 404, response.text
        assert "set-cookie" not in response.headers
        assert await _live_ids(store, planted) == before

    async def test_full_hash_is_not_the_public_id(
        self, stack: tuple[AsyncClient, MemorySessionStore, Session]
    ) -> None:
        http, store, planted = stack
        response = await http.delete(f"/auth/session/{planted.session_id}")
        assert response.status_code == 404, response.text
        assert planted.session_id in await _live_ids(store, planted)

    async def test_service_refuses_an_empty_id(
        self, stack: tuple[AsyncClient, MemorySessionStore, Session]
    ) -> None:
        _, store, planted = stack
        auth = SessionAuth(
            user_model=_RevokeUser, store=store, settings=SessionSettings()
        )
        with pytest.raises(NotFoundException):
            await auth.revoke_by_public_id(planted.user_id, "")
        assert len(await _live_ids(store, planted)) == 2


class TestExactIdRevokes:
    """The 32-char public id revokes exactly that session."""

    async def test_other_session_is_revoked_and_caller_keeps_cookie(
        self, stack: tuple[AsyncClient, MemorySessionStore, Session]
    ) -> None:
        http, store, planted = stack
        response = await http.delete(f"/auth/session/{planted.session_id[:32]}")
        assert response.status_code == 204, response.text
        assert "set-cookie" not in response.headers
        remaining = await _live_ids(store, planted)
        assert planted.session_id not in remaining
        assert len(remaining) == 1

    async def test_own_session_is_revoked_and_cookie_cleared(
        self, stack: tuple[AsyncClient, MemorySessionStore, Session]
    ) -> None:
        http, store, planted = stack
        (caller_id,) = await _live_ids(store, planted) - {planted.session_id}
        response = await http.delete(f"/auth/session/{caller_id[:32]}")
        assert response.status_code == 204, response.text
        assert "max-age=0" in response.headers["set-cookie"].lower()
        assert await _live_ids(store, planted) == {planted.session_id}
