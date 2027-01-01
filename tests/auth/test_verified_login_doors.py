"""No door opens a session for an unproven address under the login rule (#1332)."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import (
    AuthFlowEnum,
    EmailNotVerifiedException,
    UserAuthService,
    make_auth_pages_router,
    make_auth_router,
)
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.sessions import MemorySessionStore, SessionAuth
from tempest_fastapi_sdk.settings.mixins import (
    AuthSettings,
    JWTSettings,
    SessionSettings,
)
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    InMemoryThrottleBackend,
    PasswordUtils,
)

_PASSWORD = "Str0ng-pass-12!"
_NEW_PASSWORD = "An0ther-pass-9!"
_EMAIL = "ana@example.com"
_MOVED = "nova@example.com"


class _DoorUser(BaseUserModel):
    __tablename__ = "door_test_users"


_DoorToken = make_user_token_model(
    user_table="door_test_users",
    tablename="door_test_user_tokens",
    class_name="_DoorToken",
)

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture
async def factory() -> AsyncIterator[Factory]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def mail() -> FakeEmailUtils:
    return FakeEmailUtils()


def _service(mail: FakeEmailUtils | None) -> UserAuthService:
    """Build the service with the login rule on.

    Args:
        mail (FakeEmailUtils | None): The mailer.

    Returns:
        UserAuthService: The service.
    """
    return UserAuthService(
        user_model=_DoorUser,
        token_model=_DoorToken,
        auth_settings=AuthSettings(
            _env_file=None, AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True
        ),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=mail,
    )


def _sessions(**options: Any) -> SessionAuth:
    """Build the cookie-session service.

    Args:
        **options (Any): Constructor overrides.

    Returns:
        SessionAuth: The service.
    """
    return SessionAuth(
        user_model=_DoorUser,
        store=MemorySessionStore(),
        settings=SessionSettings(_env_file=None, SESSION_COOKIE_SECURE=False),
        **options,
    )


def _client(
    service: UserAuthService, factory: Factory, *, pages: bool = False, **options: Any
) -> AsyncClient:
    """Serve one of the auth routers.

    Args:
        service (UserAuthService): The service.
        factory (Factory): Opens the request sessions.
        pages (bool): Mount the HTML pages instead of the JSON routes.
        **options (Any): Router options.

    Returns:
        AsyncClient: A client of the app.
    """

    async def get_session() -> AsyncIterator[AsyncSession]:
        async with factory() as session:
            yield session

    app = FastAPI()
    register_exception_handlers(app)
    if pages:
        router = make_auth_pages_router(
            service, get_session, session_auth=_sessions(), **options
        )
    else:
        router = make_auth_router(service, session_factory=get_session, **options)
    app.include_router(router)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _add(factory: Factory, *, active: bool = True) -> None:
    """Store an account with no proven address.

    Args:
        factory (Factory): Opens the session.
        active (bool): ``is_active``.
    """
    async with factory() as session:
        user = _DoorUser(email=_EMAIL, hashed_password="", is_active=active)
        user.set_password(_PASSWORD)
        session.add(user)
        await session.commit()


async def _move(factory: Factory) -> None:
    """Change the address, so a link already mailed proves the old one.

    Args:
        factory (Factory): Opens the session.
    """
    async with factory() as session:
        user = await _load(session)
        user.email = _MOVED
        await session.commit()


async def _load(session: AsyncSession) -> _DoorUser:
    """Read the only account.

    Args:
        session (AsyncSession): An open session.

    Returns:
        _DoorUser: The account.
    """
    return (await session.execute(select(_DoorUser))).scalar_one()


def _token(mail: FakeEmailUtils) -> str:
    """Read the token of the last message.

    Args:
        mail (FakeEmailUtils): The mailer.

    Returns:
        str: The token.
    """
    found = re.search(r"(?:token=|/)([A-Za-z0-9_\-]{30,})", mail.outbox[-1].body)
    assert found is not None
    return found.group(1)


async def test_reset_changes_the_password_and_opens_no_session(
    factory: Factory, mail: FakeEmailUtils
) -> None:
    await _add(factory)
    async with _client(_service(mail), factory) as client:
        await client.post("/auth/password-reset/request", json={"email": _EMAIL})
        await _move(factory)
        response = await client.post(
            "/auth/password-reset/confirm",
            json={"token": _token(mail), "new_password": _NEW_PASSWORD},
        )
    assert response.status_code == 403
    assert response.json()["code"] == "EMAIL_NOT_VERIFIED"
    assert "access_token" not in response.text
    async with factory() as session:
        user = await _load(session)
        assert PasswordUtils().verify(_NEW_PASSWORD, user.hashed_password)
        assert user.email_verified_at is None


@pytest.mark.parametrize("pages", [False, True])
async def test_activation_activates_and_opens_no_session(
    factory: Factory, mail: FakeEmailUtils, pages: bool
) -> None:
    await _add(factory, active=False)
    service = _service(mail)
    async with factory() as session:
        await service.request_activation(session, email=_EMAIL)
        await session.commit()
    await _move(factory)
    async with _client(service, factory, pages=pages) as client:
        response = (
            await client.get(f"/activate/{_token(mail)}")
            if pages
            else await client.post(f"/auth/activate/{_token(mail)}")
        )
    assert response.status_code == 403
    assert "tempest_session=" not in response.headers.get("set-cookie", "")
    assert "access_token" not in response.text
    async with factory() as session:
        assert (await _load(session)).is_active


async def test_a_proving_link_signs_in(factory: Factory, mail: FakeEmailUtils) -> None:
    await _add(factory)
    async with _client(_service(mail), factory) as client:
        await client.post("/auth/password-reset/request", json={"email": _EMAIL})
        response = await client.post(
            "/auth/password-reset/confirm",
            json={"token": _token(mail), "new_password": _NEW_PASSWORD},
        )
    assert response.status_code == 200
    assert response.json()["access_token"]


async def test_changing_the_password_issues_no_new_pair(
    factory: Factory, mail: FakeEmailUtils
) -> None:
    await _add(factory)
    service = _service(mail)
    async with factory() as session:
        access, _ = service.issue_jwt_pair(await _load(session))
    async with _client(service, factory) as client:
        response = await client.post(
            "/auth/password-change",
            headers={"Authorization": f"Bearer {access}"},
            json={"current_password": _PASSWORD, "new_password": _NEW_PASSWORD},
        )
    assert response.status_code == 403
    async with factory() as session:
        user = await _load(session)
        assert PasswordUtils().verify(_PASSWORD, user.hashed_password)


async def test_the_pages_can_open_the_link_they_mail(
    factory: Factory, mail: FakeEmailUtils
) -> None:
    """Login page refuses, resend page mails, verification page confirms."""
    await _add(factory)

    async def post(client: AsyncClient, path: str, **fields: str) -> Any:
        page = await client.get(path)
        found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        assert found is not None
        return await client.post(path, data={"csrf_token": found.group(1), **fields})

    async with _client(_service(mail), factory, pages=True) as client:
        refused = await post(client, "/login", email=_EMAIL, password=_PASSWORD)
        assert refused.status_code == 403
        await post(client, "/activation/request", email=_EMAIL)
        bad = await client.get("/email-verify/not-a-token")
        assert bad.status_code == 400
        confirmed = await client.get(f"/email-verify/{_token(mail)}")
        assert confirmed.status_code == 200
        entered = await post(client, "/login", email=_EMAIL, password=_PASSWORD)
        assert entered.status_code == 303


async def test_the_right_password_gives_the_budget_back(
    factory: Factory, mail: FakeEmailUtils
) -> None:
    await _add(factory)
    throttle = AttemptThrottle(
        InMemoryThrottleBackend(), max_attempts=2, window_seconds=60
    )
    async with _client(_service(mail), factory, login_throttle=throttle) as client:
        answers = [
            await client.post(
                "/auth/login", json={"email": _EMAIL, "password": _PASSWORD}
            )
            for _ in range(4)
        ]
    assert [answer.status_code for answer in answers] == [403] * 4


@pytest.mark.parametrize("pages", [False, True])
def test_a_service_without_a_mailer_is_refused(factory: Factory, pages: bool) -> None:
    with pytest.raises(RuntimeError, match="without a mailer"):
        _client(_service(None), factory, pages=pages)


def test_excluding_the_way_out_warns(
    factory: Factory, mail: FakeEmailUtils, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        _client(_service(mail), factory, exclude={AuthFlowEnum.EMAIL_VERIFY})
    assert "exclude drops EMAIL_VERIFY" in caplog.text


@pytest.mark.parametrize("required", [False, True])
async def test_session_auth_follows_its_own_flag(
    factory: Factory, required: bool
) -> None:
    await _add(factory)
    sessions = _sessions(require_verified_email=required)
    async with factory() as session:
        if not required:
            await sessions.authenticate(session, email=_EMAIL, password=_PASSWORD)
            return
        with pytest.raises(EmailNotVerifiedException):
            await sessions.authenticate(session, email=_EMAIL, password=_PASSWORD)
