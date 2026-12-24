"""Logging out of every device from a cookie session (#1246).

The bearer logout takes ``all_sessions`` next to the refresh token, but a
browser app cannot read an ``HttpOnly`` refresh cookie to send it there, and
the cookie logout only ever ended the current session. These tests run two
devices of the same account, plus a bystander, through the cookie routes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import TokenDelivery, UserAuthService, make_auth_router
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    make_user_refresh_token_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings

PASSWORD: str = "strong-pass-12-chars"


class _LogoutUser(BaseUserModel):
    __tablename__ = "cookie_logout_users"


_LogoutUserToken = make_user_token_model(
    user_table="cookie_logout_users",
    tablename="cookie_logout_user_tokens",
    class_name="_LogoutUserToken",
)

_LogoutRefreshToken = make_user_refresh_token_model(
    user_table="cookie_logout_users",
    tablename="cookie_logout_refresh_tokens",
    class_name="_LogoutRefreshToken",
)


@pytest.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Yield a session factory over one shared in-memory database."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def build_app(
    factory: async_sessionmaker[AsyncSession],
    *,
    delivery: TokenDelivery = "cookie",
    stateless: bool = False,
) -> FastAPI:
    """Mount the auth router over two accounts, ``ana`` and ``bia``.

    Args:
        factory (async_sessionmaker[AsyncSession]): Where sessions come from.
        delivery (TokenDelivery): The token delivery mode.
        stateless (bool): Leave ``refresh_token_model`` out.

    Returns:
        FastAPI: The application.
    """
    service = UserAuthService(
        user_model=_LogoutUser,
        token_model=_LogoutUserToken,
        auth_settings=AuthSettings(
            _env_file=None,
            AUTH_AUTO_ACTIVATE=True,
            AUTH_TOKEN_DELIVERY=delivery,
            AUTH_COOKIE_SECURE=False,
        ),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
        refresh_token_model=None if stateless else _LogoutRefreshToken,
    )
    async with factory() as session:
        for name in ("ana", "bia"):
            await service.signup(session, email=f"{name}@a.com", password=PASSWORD)
        await session.commit()

    async def session_factory() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(make_auth_router(service, session_factory=session_factory))
    return app


async def device(app: FastAPI, name: str, *, prefix: str = "/auth") -> AsyncClient:
    """Log ``name`` in on a client with its own cookie jar.

    Args:
        app (FastAPI): The application.
        name (str): The account's local part.
        prefix (str): Where the cookie routes live.

    Returns:
        AsyncClient: The logged-in client.
    """
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://t")
    login = await client.post(
        f"{prefix}/login", json={"email": f"{name}@a.com", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text
    assert client.cookies.get("refresh_token")
    return client


def clears_both_cookies(response: Response) -> bool:
    """Tell whether ``response`` expires the access and the refresh cookie.

    Args:
        response (Response): The logout response.

    Returns:
        bool: ``True`` when both are deleted.
    """
    expired = [
        header.split("=", 1)[0]
        for header in response.headers.get_list("set-cookie")
        if "Max-Age=0" in header
    ]
    return sorted(expired) == ["access_token", "refresh_token"]


@pytest.mark.parametrize(
    ("delivery", "prefix"), [("cookie", "/auth"), ("both", "/auth/cookie")]
)
async def test_every_device_is_logged_out(
    factory: async_sessionmaker[AsyncSession], delivery: TokenDelivery, prefix: str
) -> None:
    app = await build_app(factory, delivery=delivery)
    laptop = await device(app, "ana", prefix=prefix)
    phone = await device(app, "ana", prefix=prefix)
    bystander = await device(app, "bia", prefix=prefix)

    logout = await laptop.post(f"{prefix}/logout", json={"all_sessions": True})

    assert logout.status_code == 204, logout.text
    assert clears_both_cookies(logout)
    assert (await phone.post(f"{prefix}/refresh")).status_code == 401
    assert (await bystander.post(f"{prefix}/refresh")).status_code == 200


@pytest.mark.parametrize("body", [None, {}, {"all_sessions": False}])
async def test_only_the_current_session_ends_by_default(
    factory: async_sessionmaker[AsyncSession], body: dict[str, bool] | None
) -> None:
    app = await build_app(factory)
    laptop = await device(app, "ana")
    phone = await device(app, "ana")
    refresh = laptop.cookies["refresh_token"]

    logout = (
        await laptop.post("/auth/logout")
        if body is None
        else await laptop.post("/auth/logout", json=body)
    )

    assert logout.status_code == 204, logout.text
    assert clears_both_cookies(logout)
    laptop.cookies.set("refresh_token", refresh)
    assert (await laptop.post("/auth/refresh")).status_code == 401
    assert (await phone.post("/auth/refresh")).status_code == 200


async def test_without_the_cookie_nobody_is_identified(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """The refresh cookie names the account; without it nothing is revoked."""
    app = await build_app(factory)
    phone = await device(app, "ana")

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://t"
    ) as stranger:
        logout = await stranger.post("/auth/logout", json={"all_sessions": True})

    assert logout.status_code == 204, logout.text
    assert clears_both_cookies(logout)
    assert (await phone.post("/auth/refresh")).status_code == 200


async def test_stateless_refresh_tokens_only_lose_the_cookies(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """A stateless JWT has no row to revoke, so the other device goes on."""
    app = await build_app(factory, stateless=True)
    laptop = await device(app, "ana")
    phone = await device(app, "ana")

    logout = await laptop.post("/auth/logout", json={"all_sessions": True})

    assert logout.status_code == 204, logout.text
    assert clears_both_cookies(logout)
    assert (await phone.post("/auth/refresh")).status_code == 200


async def test_a_body_that_is_not_json_is_still_ignored(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """The route read no body before it had one; a form's token keeps working."""
    app = await build_app(factory)
    laptop = await device(app, "ana")

    logout = await laptop.post("/auth/logout", data={"csrf_token": "x"})

    assert logout.status_code == 204, logout.text
    assert clears_both_cookies(logout)


async def test_a_wrong_all_sessions_is_not_read_as_no(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    """Ending one session when asked for all would look like it worked."""
    app = await build_app(factory)
    laptop = await device(app, "ana")

    logout = await laptop.post("/auth/logout", json={"all_sessions": "everyone"})

    assert logout.status_code == 422, logout.text


async def test_the_body_is_documented_as_optional(
    factory: async_sessionmaker[AsyncSession],
) -> None:
    app = await build_app(factory)

    body = app.openapi()["paths"]["/auth/logout"]["post"]["requestBody"]

    assert not body.get("required", False)
    assert "CookieLogoutSchema" in str(body["content"]["application/json"])
