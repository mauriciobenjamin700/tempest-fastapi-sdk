"""The action and the lens for accounts with an unconfirmed e-mail (#1332)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Lens,
    UserModelAuthBackend,
    make_admin_router,
    make_send_email_verification_action,
)
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.testing import admin_login
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.datetime import utcnow


class _EvaUser(BaseUserModel):
    __tablename__ = "eva_test_users"


_EvaToken = make_user_token_model(
    user_table="eva_test_users",
    tablename="eva_test_user_tokens",
    class_name="_EvaToken",
)
_LIST = "/admin/m/eva_test_users/?lens=sem-e-mail"


@pytest.fixture
async def db() -> AsyncIterator[AsyncDatabaseManager]:
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    async with manager.get_session_context() as session:
        root = _EvaUser(
            email="root@example.com",
            hashed_password="",
            is_admin=True,
            email_verified_at=utcnow(),
        )
        root.set_password("hunter2")
        session.add_all(
            [root, _EvaUser(email="ana@example.com", hashed_password="x")],
        )
        await session.commit()
    yield manager
    await manager.drop_tables()
    await manager.disconnect()


async def test_lens_finds_and_action_mails_the_unconfirmed(
    db: AsyncDatabaseManager,
) -> None:
    mail = FakeEmailUtils()
    service = UserAuthService(
        user_model=_EvaUser,
        token_model=_EvaToken,
        auth_settings=AuthSettings(_env_file=None),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 48),
        email=mail,
    )
    site = AdminSite(title="Test Admin")
    site.register(
        AdminModel(
            model=_EvaUser,
            list_display=[_EvaUser.email],
            actions=[make_send_email_verification_action(service)],
            lenses=[Lens("Sem e-mail", filters={"email_verified_at": None})],
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(_EvaUser),
            secret_key="x" * 48,
            cookie_secure=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "root@example.com", "hunter2")
        page = await client.get(_LIST)
        ids = re.findall(r'name="ids" value="([^"]+)"', page.text)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        assert token is not None
        assert len(ids) == 1
        assert "ana@example.com" in page.text
        done = await client.post(
            "/admin/m/eva_test_users/bulk",
            data={
                "csrf_token": token.group(1),
                "action": "custom:send_email_verification",
                "ids": ids,
            },
            follow_redirects=True,
        )
    assert "1 link(s) enviado(s)." in done.text
    assert len(mail.outbox) == 1
    async with db.get_session_context() as session:
        assert await session.scalar(select(func.count()).select_from(_EvaToken)) == 1
