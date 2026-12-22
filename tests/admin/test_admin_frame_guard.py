"""Every admin response refuses to be framed by a foreign origin.

The panel's pages carry one-click writes and the create form is
pre-filled from the query string, so a page any origin can frame is a
clickjacking target. ``make_admin_router(frame_ancestors=...)`` sends
``Content-Security-Policy: frame-ancestors`` (and ``X-Frame-Options`` when
it can express the list) on every response, ``'none'`` by default.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Response
from httpx import ASGITransport, AsyncClient
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.admin._frame_guard import (
    apply_frame_guard,
    frame_guard_headers,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_login

SECRET: str = "z" * 48


class FrameUser(BaseUserModel):
    __tablename__ = "admin_frame_users"


class FrameNote(BaseModel):
    __tablename__ = "admin_frame_notes"
    title: Mapped[str] = mapped_column(String(64), nullable=False)


AppFactory = Callable[..., FastAPI]


@pytest.fixture
async def make_app() -> AsyncIterator[AppFactory]:
    """Yield a factory mounting the admin with the given router kwargs.

    Yields:
        AppFactory: ``make_app(**kwargs) -> FastAPI``.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = FrameUser(email="root@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        session.add(user)
        await session.commit()

    def _make(**kwargs: Any) -> FastAPI:
        site = AdminSite(title="Frame Admin")
        site.register(AdminModel(model=FrameNote))
        app = FastAPI()
        app.include_router(
            make_admin_router(
                site,
                db=db,
                auth_backend=UserModelAuthBackend(FrameUser),
                secret_key=SECRET,
                cookie_secure=False,
                **kwargs,
            )
        )
        return app

    yield _make
    await db.drop_tables()
    await db.disconnect()


async def _responses(app: FastAPI) -> list[httpx.Response]:
    """Fetch the login page, then sign in and fetch the prefilled create form.

    Args:
        app (FastAPI): The app.

    Returns:
        list[httpx.Response]: The login page and the create form.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.get("/admin/login")
        await admin_login(client, "root@example.com", "hunter2")
        create = await client.get(
            f"/admin/m/{FrameNote.__tablename__}/new?title=attacker"
        )
    assert login.status_code == 200
    assert create.status_code == 200
    return [login, create]


@pytest.mark.asyncio
async def test_default_denies_every_frame(make_app: AppFactory) -> None:
    for response in await _responses(make_app()):
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["content-security-policy"] == "frame-ancestors 'none'"


@pytest.mark.asyncio
async def test_self_allows_the_same_origin(make_app: AppFactory) -> None:
    for response in await _responses(make_app(frame_ancestors="'self'")):
        assert response.headers["x-frame-options"] == "SAMEORIGIN"
        assert response.headers["content-security-policy"] == "frame-ancestors 'self'"


@pytest.mark.asyncio
async def test_a_custom_list_goes_in_the_csp_only(make_app: AppFactory) -> None:
    allowed = "'self' https://ops.example"
    for response in await _responses(make_app(frame_ancestors=allowed)):
        assert "x-frame-options" not in response.headers
        assert response.headers["content-security-policy"] == (
            f"frame-ancestors {allowed}"
        )


@pytest.mark.asyncio
async def test_none_sends_neither_header(make_app: AppFactory) -> None:
    for response in await _responses(make_app(frame_ancestors=None)):
        assert "x-frame-options" not in response.headers
        assert "content-security-policy" not in response.headers


def test_an_existing_csp_gains_the_directive() -> None:
    response = Response(headers={"Content-Security-Policy": "default-src 'self';"})
    apply_frame_guard(response, frame_guard_headers("'none'"))
    assert response.headers["content-security-policy"] == (
        "default-src 'self'; frame-ancestors 'none'"
    )
    assert response.headers["x-frame-options"] == "DENY"


def test_an_existing_frame_ancestors_is_kept() -> None:
    response = Response(
        headers={
            "Content-Security-Policy": "frame-ancestors 'self'",
            "X-Frame-Options": "SAMEORIGIN",
        }
    )
    apply_frame_guard(response, frame_guard_headers("'none'"))
    assert response.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
