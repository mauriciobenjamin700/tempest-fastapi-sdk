"""``all_sessions=True`` ends the cookie sessions of the pages router too.

``make_auth_pages_router`` opens opaque ``SessionAuth`` cookies over the same
``UserAuthService`` and registers their store with ``add_session_revoker``.
The credential changes ran the registered revokers; the logout did not, so a
"log out of every device" answered ``204`` and the pages session kept
answering ``200`` on a protected route.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    register_exception_handlers,
)
from tempest_fastapi_sdk.auth import (
    UserAuthService,
    make_auth_pages_router,
    make_auth_router,
)
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    make_user_refresh_token_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.sessions import (
    MemorySessionStore,
    SessionAuth,
    make_session_user_dependency,
)
from tempest_fastapi_sdk.settings.mixins import (
    AuthSettings,
    JWTSettings,
    SessionSettings,
)
from tempest_fastapi_sdk.sse import SSEBroker
from tests.auth.test_auth_pages import SESSION_COOKIE, _form

PASSWORD: str = "strong-pass-12-chars"

Transport = Literal["bearer", "cookie"]
"""How the logout presents the refresh token."""


class _StoresUser(BaseUserModel):
    __tablename__ = "logout_stores_users"


_StoresUserToken = make_user_token_model(
    user_table="logout_stores_users",
    tablename="logout_stores_user_tokens",
    class_name="_StoresUserToken",
)

_StoresRefreshToken = make_user_refresh_token_model(
    user_table="logout_stores_users",
    tablename="logout_stores_refresh_tokens",
    class_name="_StoresRefreshToken",
)


@dataclass
class Stack:
    """The app plus what the tests reach into.

    Attributes:
        app (FastAPI): Both auth routers and a protected ``GET /me``.
        service (UserAuthService): The service the two routers share.
        factory (async_sessionmaker[AsyncSession]): Direct DB access.
    """

    app: FastAPI
    service: UserAuthService
    factory: async_sessionmaker[AsyncSession]

    def client(self) -> AsyncClient:
        """Return a browser with an empty cookie jar.

        Returns:
            AsyncClient: The client; a server error answers ``500``.
        """
        transport = ASGITransport(app=self.app, raise_app_exceptions=False)
        return AsyncClient(transport=transport, base_url="http://t")


@dataclass
class FlakyRevoker:
    """A session store that is down until told otherwise.

    Attributes:
        down (bool): Whether a call raises.
        calls (list[UUID]): The users it was asked to revoke.
    """

    down: bool = True
    calls: list[UUID] = field(default_factory=list)

    async def revoke(self, user_id: UUID) -> int:
        """Record the call, then fail while the store is down.

        Args:
            user_id (UUID): The account.

        Returns:
            int: One ended session.

        Raises:
            ConnectionError: While :attr:`down`.
        """
        self.calls.append(user_id)
        if self.down:
            raise ConnectionError("session store unreachable")
        return 1


@pytest.fixture
async def build() -> AsyncIterator[Callable[..., Awaitable[Stack]]]:
    """Yield a builder of the stack over one in-memory database."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def make(*, stateless: bool = False) -> Stack:
        return await _stack(factory, stateless=stateless)

    yield make
    await engine.dispose()


async def _stack(
    factory: async_sessionmaker[AsyncSession], *, stateless: bool
) -> Stack:
    """Mount the JSON and the pages router over ``ana`` and ``bia``.

    Args:
        factory (async_sessionmaker[AsyncSession]): Where sessions come from.
        stateless (bool): Leave ``refresh_token_model`` out.

    Returns:
        Stack: The app and its parts.
    """
    service = UserAuthService(
        user_model=_StoresUser,
        token_model=_StoresUserToken,
        auth_settings=AuthSettings(
            _env_file=None,
            AUTH_AUTO_ACTIVATE=True,
            AUTH_TOKEN_DELIVERY="both",
            AUTH_COOKIE_SECURE=False,
        ),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
        refresh_token_model=None if stateless else _StoresRefreshToken,
    )
    async with factory() as session:
        for name in ("ana", "bia"):
            await service.signup(session, email=f"{name}@a.com", password=PASSWORD)
        await session.commit()

    async def session_factory() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    session_auth = SessionAuth(
        user_model=_StoresUser,
        store=MemorySessionStore(),
        settings=SessionSettings(_env_file=None, SESSION_COOKIE_SECURE=False),
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(make_auth_router(service, session_factory=session_factory))
    app.include_router(
        make_auth_pages_router(service, session_factory, session_auth=session_auth)
    )
    current_user = Depends(
        make_session_user_dependency(
            _StoresUser, session_factory, session_auth=session_auth
        )
    )

    @app.get("/me")
    async def me(user: _StoresUser = current_user) -> dict[str, str]:
        return {"email": user.email}

    return Stack(app, service, factory)


async def pages_browser(stack: Stack, name: str) -> AsyncClient:
    """Log ``name`` in through the ``/login`` page.

    Args:
        stack (Stack): The app.
        name (str): The account's local part.

    Returns:
        AsyncClient: A browser holding the pages session cookie.
    """
    browser = stack.client()
    await _form(browser, "/login", email=f"{name}@a.com", password=PASSWORD)
    assert browser.cookies.get(SESSION_COOKIE)
    assert (await browser.get("/me")).status_code == 200
    return browser


async def json_client(stack: Stack, name: str) -> AsyncClient:
    """Log ``name`` in through the cookie JSON route.

    Args:
        stack (Stack): The app.
        name (str): The account's local part.

    Returns:
        AsyncClient: A client holding the refresh cookie.
    """
    client = stack.client()
    login = await client.post(
        "/auth/cookie/login", json={"email": f"{name}@a.com", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    return client


async def logout(
    client: AsyncClient, transport: Transport, *, all_sessions: bool = True
) -> Response:
    """Log out presenting the refresh token one way or the other.

    Args:
        client (AsyncClient): The logged-in client.
        transport (Transport): ``bearer`` sends the token in the body.
        all_sessions (bool): How far the logout reaches.

    Returns:
        Response: The logout response.
    """
    if transport == "cookie":
        return await client.post(
            "/auth/cookie/logout", json={"all_sessions": all_sessions}
        )
    return await client.post(
        "/auth/logout",
        json={
            "refresh_token": client.cookies["refresh_token"],
            "all_sessions": all_sessions,
        },
    )


async def refresh_status(stack: Stack, token: str) -> int:
    """Try to exchange ``token``.

    Args:
        stack (Stack): The app.
        token (str): The refresh token.

    Returns:
        int: The status of ``POST /auth/refresh``.
    """
    async with stack.client() as client:
        response = await client.post("/auth/refresh", json={"refresh_token": token})
    return response.status_code


@pytest.mark.parametrize("transport", ["bearer", "cookie"])
class TestLogoutEverywhere:
    async def test_the_pages_session_ends(
        self, build: Callable[..., Awaitable[Stack]], transport: Transport
    ) -> None:
        stack = await build()
        browser = await pages_browser(stack, "ana")
        bystander = await pages_browser(stack, "bia")
        client = await json_client(stack, "ana")

        response = await logout(client, transport)

        assert response.status_code == 204, response.text
        assert (await browser.get("/me")).status_code == 401
        assert (await bystander.get("/me")).status_code == 200

    async def test_the_registered_event_streams_end(
        self, build: Callable[..., Awaitable[Stack]], transport: Transport
    ) -> None:
        """``sse_router`` registers its broker on the service by itself."""
        stack = await build()
        broker = SSEBroker(heartbeat_seconds=None)
        stack.service.db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        stack.service.sse_router(broker)
        async with stack.factory() as session:
            ids = dict(
                (await session.execute(select(_StoresUser.email, _StoresUser.id))).all()
            )
        broker.register(str(ids["ana@a.com"]))
        broker.register(str(ids["bia@a.com"]))
        client = await json_client(stack, "ana")

        response = await logout(client, transport)

        assert response.status_code == 204, response.text
        assert broker.local_subscribers(str(ids["ana@a.com"])) == 0
        assert broker.local_subscribers(str(ids["bia@a.com"])) == 1

    async def test_a_plain_logout_leaves_the_pages_session(
        self, build: Callable[..., Awaitable[Stack]], transport: Transport
    ) -> None:
        stack = await build()
        browser = await pages_browser(stack, "ana")
        client = await json_client(stack, "ana")

        response = await logout(client, transport, all_sessions=False)

        assert response.status_code == 204, response.text
        assert (await browser.get("/me")).status_code == 200

    async def test_a_failing_store_does_not_keep_the_refresh_token(
        self, build: Callable[..., Awaitable[Stack]], transport: Transport
    ) -> None:
        """The refresh token dies, the client is told, and a retry finishes."""
        stack = await build()
        browser = await pages_browser(stack, "ana")
        phone = (await json_client(stack, "ana")).cookies["refresh_token"]
        client = await json_client(stack, "ana")
        token = client.cookies["refresh_token"]
        store = FlakyRevoker()
        stack.service.session_revokers.insert(0, store.revoke)

        failed = await logout(client, transport)

        assert failed.status_code == 500, failed.text
        assert "set-cookie" not in failed.headers
        assert await refresh_status(stack, token) == 401
        assert await refresh_status(stack, phone) == 401
        assert (await browser.get("/me")).status_code == 401

        store.down = False
        retried = await logout(client, transport)

        assert retried.status_code == 204, retried.text
        assert len(store.calls) == 2


class TestStateless:
    async def test_the_cookie_logout_ends_the_pages_session(
        self, build: Callable[..., Awaitable[Stack]]
    ) -> None:
        """The refresh JWT has no row, but its ``sub`` names the account."""
        stack = await build(stateless=True)
        browser = await pages_browser(stack, "ana")
        bystander = await pages_browser(stack, "bia")
        client = await json_client(stack, "ana")

        response = await logout(client, "cookie")

        assert response.status_code == 204, response.text
        assert (await browser.get("/me")).status_code == 401
        assert (await bystander.get("/me")).status_code == 200

    async def test_a_plain_logout_leaves_the_pages_session(
        self, build: Callable[..., Awaitable[Stack]]
    ) -> None:
        stack = await build(stateless=True)
        browser = await pages_browser(stack, "ana")
        client = await json_client(stack, "ana")

        response = await logout(client, "cookie", all_sessions=False)

        assert response.status_code == 204, response.text
        assert (await browser.get("/me")).status_code == 200

    @pytest.mark.parametrize("kind", ["garbage", "access", "foreign-subject"])
    async def test_a_token_that_is_not_a_refresh_token_revokes_nothing(
        self, build: Callable[..., Awaitable[Stack]], kind: str
    ) -> None:
        """An access token must not reach further than it does on ``/refresh``."""
        stack = await build(stateless=True)
        browser = await pages_browser(stack, "ana")
        client = await json_client(stack, "ana")
        token = {
            "garbage": "not-a-jwt",
            "access": client.cookies["access_token"],
            "foreign-subject": stack.service.jwt.encode({"sub": "42", "refresh": True}),
        }[kind]
        stranger = stack.client()
        stranger.cookies.set("refresh_token", token)

        response = await logout(stranger, "cookie")

        assert response.status_code == 204, response.text
        assert (await browser.get("/me")).status_code == 200


class TestServiceContract:
    async def _account(self, stack: Stack) -> UUID:
        async with stack.factory() as session:
            found = await session.scalar(
                select(_StoresUser.id).where(_StoresUser.email == "ana@a.com")
            )
        assert found is not None
        return found

    async def test_every_store_is_asked_even_after_a_failure(
        self,
        build: Callable[..., Awaitable[Stack]],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        stack = await build()
        user_id = await self._account(stack)
        first, second, third = FlakyRevoker(), FlakyRevoker(), FlakyRevoker(down=False)
        stack.service.session_revokers[:] = [first.revoke, second.revoke, third.revoke]

        with caplog.at_level(logging.ERROR, "tempest_fastapi_sdk.auth.service"):
            async with stack.factory() as session:
                with pytest.raises(ConnectionError):
                    await stack.service.revoke_user_sessions(session, user_id=user_id)

        assert first.calls == second.calls == third.calls == [user_id]
        assert len(caplog.records) == 2

    async def test_a_password_change_is_undone_with_the_revocation(
        self, build: Callable[..., Awaitable[Stack]]
    ) -> None:
        """A credential change keeps being all or nothing."""
        stack = await build()
        user_id = await self._account(stack)
        token = (await json_client(stack, "ana")).cookies["refresh_token"]
        stack.service.session_revokers[:] = [FlakyRevoker().revoke]

        async with stack.factory() as session:
            user = await session.get(_StoresUser, user_id)
            assert user is not None
            with pytest.raises(ConnectionError):
                await stack.service.change_password(
                    session,
                    user=user,
                    current_password=PASSWORD,
                    new_password="brand-new-password-99",
                )

        await json_client(stack, "ana")
        assert await refresh_status(stack, token) == 200

    async def test_what_the_caller_had_staged_is_not_committed(
        self, build: Callable[..., Awaitable[Stack]]
    ) -> None:
        """Only the revocation outlives the failure, not the caller's writes."""
        stack = await build()
        user_id = await self._account(stack)
        token = (await json_client(stack, "ana")).cookies["refresh_token"]
        stack.service.session_revokers[:] = [FlakyRevoker().revoke]

        async with stack.factory() as session:
            user = await session.get(_StoresUser, user_id)
            assert user is not None
            user.email = "staged@a.com"
            with pytest.raises(ConnectionError):
                await stack.service.revoke_refresh_token(
                    session, refresh_token=token, all_sessions=True
                )

        assert await self._account(stack) == user_id
        assert await refresh_status(stack, token) == 401
