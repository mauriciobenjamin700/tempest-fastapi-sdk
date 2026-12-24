"""A service without a mailer never hands an e-mailed link to the caller (#1253).

``UserAuthService(email=None)`` — the constructor default — used to return
the activation, reset, e-mail change, verification and recovery links in the
response, as if ``AUTH_RETURN_TOKEN_IN_RESPONSE`` were on. Production already
answered ``503`` for it (``test_production_link_surfacing.py``), but a host
whose ``ENV`` is ``development`` or ``test`` gave an anonymous ``POST
/auth/password-reset/request`` a working ``reset_url`` for any account. Now
the flag is the only thing that puts a link in a response; without it and
without a mailer the answer is the one a sent mail gets, and the server log
says the link went nowhere.
"""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import (
    UserAuthService,
    make_auth_pages_router,
    make_auth_router,
)
from tempest_fastapi_sdk.auth.form_csrf import FORM_CSRF_COOKIE
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.sessions import MemorySessionStore, SessionAuth
from tempest_fastapi_sdk.settings import AuthSettings, JWTSettings, SessionSettings
from tempest_fastapi_sdk.testing.fakes.email import FakeEmailUtils


class _MmUser(BaseUserModel):
    __tablename__ = "mm_test_users"


_MmUserToken = make_user_token_model(
    user_table="mm_test_users",
    tablename="mm_test_user_tokens",
    class_name="_MmUserToken",
)

PASSWORD: str = "strong-pass-12-chars"

KNOWN: str = "ana@acme.com"

SERVICE_LOGGER: str = "tempest_fastapi_sdk.auth.service"


@dataclass
class World:
    """A running app and what the tests reach into.

    Attributes:
        client (AsyncClient): Drives the app over ASGI.
        service (UserAuthService): The mounted service.
        factory (async_sessionmaker[AsyncSession]): Direct DB access.
    """

    client: AsyncClient
    service: UserAuthService
    factory: async_sessionmaker[AsyncSession]

    async def seed(self, *, active: bool = True) -> BaseUserModel:
        """Insert the known account.

        Args:
            active (bool): Whether the account is active.

        Returns:
            BaseUserModel: The committed account.
        """
        async with self.factory() as session:
            user = await self.service.admin_create_user(
                session, email=KNOWN, password=PASSWORD
            )
            user.is_active = active
            await session.commit()
            return user

    async def bearer(self, user: BaseUserModel) -> dict[str, str]:
        """Return the header authenticating ``user``.

        Args:
            user (BaseUserModel): The caller.

        Returns:
            dict[str, str]: The ``Authorization`` header.
        """
        async with self.factory() as session:
            access, _ = await self.service.issue_token_pair(session, user)
        return {"Authorization": f"Bearer {access}"}


@pytest.fixture
async def world(request: pytest.FixtureRequest) -> AsyncIterator[World]:
    """Yield an app under ``ENV=test`` over a service without a mailer.

    Parametrize indirectly with ``True`` to turn
    ``AUTH_RETURN_TOKEN_IN_RESPONSE`` on.

    Args:
        request (pytest.FixtureRequest): Carries the flag.

    Yields:
        World: The running app.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def session_dependency() -> AsyncIterator[AsyncSession]:
        async with factory() as opened:
            yield opened

    service = UserAuthService(
        user_model=_MmUser,
        token_model=_MmUserToken,  # type: ignore[arg-type]
        auth_settings=AuthSettings(
            _env_file=None,  # type: ignore[call-arg]
            AUTH_RETURN_TOKEN_IN_RESPONSE=getattr(request, "param", False),
            AUTH_EMAIL_RECOVERY_ENABLED=True,
            AUTH_ACTIVATION_URL_TEMPLATE="http://test/activate?token={token}",
        ),
        jwt_settings=JWTSettings(JWT_SECRET="x" * 32),
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(make_auth_router(service, session_factory=session_dependency))
    app.include_router(
        make_auth_pages_router(
            service,
            session_dependency,
            session_auth=SessionAuth(
                user_model=_MmUser,
                store=MemorySessionStore(),
                settings=SessionSettings(SESSION_COOKIE_SECURE=False),
            ),
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        yield World(client=client, service=service, factory=factory)
    await engine.dispose()


def assert_link_went_nowhere(caplog: pytest.LogCaptureFixture, kind: str) -> None:
    """Assert the server logged one warning about ``kind``, without the token.

    Args:
        caplog (pytest.LogCaptureFixture): The captured records.
        kind (str): Which link.
    """
    records = [record for record in caplog.records if record.name == SERVICE_LOGGER]
    assert [record.levelno for record in records] == [logging.WARNING]
    message = records[0].getMessage()
    assert kind in message
    assert "AUTH_RETURN_TOKEN_IN_RESPONSE" in message
    assert "token=" not in message
    assert "http" not in message


class TestAnonymousRoutes:
    """The routes anyone can call without a session."""

    async def test_password_reset(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Point 1: the reset link of somebody else's account."""
        await world.seed()
        known = await world.client.post(
            "/auth/password-reset/request", json={"email": KNOWN}
        )
        assert known.status_code == 202
        assert known.json()["reset_url"] is None
        assert_link_went_nowhere(caplog, "password_reset")
        unknown = await world.client.post(
            "/auth/password-reset/request", json={"email": "ghost@acme.com"}
        )
        assert (unknown.status_code, unknown.json()) == (202, known.json())

    async def test_activation_resend(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Point 5: the activation link of a pending account."""
        await world.seed(active=False)
        known = await world.client.post(
            "/auth/activation/request", json={"email": KNOWN}
        )
        assert known.status_code == 202
        assert known.json()["activation_url"] is None
        assert_link_went_nowhere(caplog, "activation")
        unknown = await world.client.post(
            "/auth/activation/request", json={"email": "ghost@acme.com"}
        )
        assert (unknown.status_code, unknown.json()) == (202, known.json())

    async def test_email_recovery(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Point 4: the link moving an account to another address."""
        await world.seed()
        payload = {
            "email": KNOWN,
            "new_email": "new@acme.com",
            "current_password": PASSWORD,
        }
        known = await world.client.post("/auth/email-recovery/request", json=payload)
        assert known.status_code == 202
        assert known.json()["confirm_url"] is None
        assert_link_went_nowhere(caplog, "email_change")
        wrong = await world.client.post(
            "/auth/email-recovery/request",
            json={**payload, "current_password": "another-pass-12-chars"},
        )
        assert (wrong.status_code, wrong.json()) == (202, known.json())

    async def test_signup_route(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Not listed in #1253: signup activates an address nobody proved."""
        response = await world.client.post(
            "/auth/signup", json={"email": "bia@acme.com", "password": PASSWORD}
        )
        assert response.status_code == 201
        assert response.json()["activation_required"] is True
        assert response.json()["activation_url"] is None
        assert_link_went_nowhere(caplog, "activation")

    async def test_signup_page(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Not listed in #1253: the HTML twin of the signup route."""
        response = await post_signup_form(world)
        assert response.status_code == 200
        assert "bia@acme.com" in response.text
        assert "/activate" not in response.text
        assert_link_went_nowhere(caplog, "activation")


class TestBearerRoutes:
    """The routes the account holder calls with a session."""

    async def test_email_change(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Point 2: the link that confirms an address nobody read."""
        user = await world.seed()
        response = await world.client.post(
            "/auth/email-change/request",
            json={"current_password": PASSWORD, "new_email": "new@acme.com"},
            headers=await world.bearer(user),
        )
        assert response.status_code == 202
        assert response.json()["confirm_url"] is None
        assert_link_went_nowhere(caplog, "email_change")

    async def test_email_verification(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Point 3: the re-verification link."""
        user = await world.seed()
        response = await world.client.post(
            "/auth/email-verify/request", headers=await world.bearer(user)
        )
        assert response.status_code == 202
        assert response.json()["confirm_url"] is None
        assert_link_went_nowhere(caplog, "email_verification")


class TestFlagStillSurfaces:
    """``AUTH_RETURN_TOKEN_IN_RESPONSE`` is the one way to get a link back."""

    @pytest.mark.parametrize("world", [True], indirect=True)
    async def test_the_flag_returns_every_link(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        user = await world.seed()
        reset = await world.client.post(
            "/auth/password-reset/request", json={"email": KNOWN}
        )
        change = await world.client.post(
            "/auth/email-change/request",
            json={"current_password": PASSWORD, "new_email": "new@acme.com"},
            headers=await world.bearer(user),
        )
        verify = await world.client.post(
            "/auth/email-verify/request", headers=await world.bearer(user)
        )
        signup = await world.client.post(
            "/auth/signup", json={"email": "caio@acme.com", "password": PASSWORD}
        )
        resend = await world.client.post(
            "/auth/activation/request", json={"email": "caio@acme.com"}
        )
        page = await post_signup_form(world)
        assert "token=" in reset.json()["reset_url"]
        assert "token=" in change.json()["confirm_url"]
        assert "token=" in verify.json()["confirm_url"]
        assert "token=" in signup.json()["activation_url"]
        assert "token=" in resend.json()["activation_url"]
        assert "/activate" in page.text
        assert [r for r in caplog.records if r.name == SERVICE_LOGGER] == []

    async def test_a_wired_mailer_gets_the_link_and_logs_nothing(
        self, world: World, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Control: with a mailer the link goes out and only there."""
        await world.seed()
        mailer = FakeEmailUtils()
        world.service.email = mailer  # type: ignore[assignment]
        response = await world.client.post(
            "/auth/password-reset/request", json={"email": KNOWN}
        )
        assert response.json()["reset_url"] is None
        assert len(mailer.outbox) == 1
        assert [r for r in caplog.records if r.name == SERVICE_LOGGER] == []


async def post_signup_form(world: World) -> Response:
    """Submit the signup page the way a browser without JavaScript does.

    Args:
        world (World): The running app.

    Returns:
        Response: The page answered to the ``POST``.
    """
    page = await world.client.get("/signup")
    match = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert match is not None
    assert FORM_CSRF_COOKIE in world.client.cookies
    return await world.client.post(
        "/signup",
        data={
            "csrf_token": match.group(1),
            "email": "bia@acme.com",
            "password": PASSWORD,
        },
    )
