"""``current_user_dependency(optional=True)`` — a visitor is not a dead session (#1206).

With ``soft=True`` a public route answers ``None`` both for who sent no
token and for who sent an expired one, so the owner whose session died got
the visitor's version with ``200`` and nothing told the app to refresh. The
optional mode returns ``None`` only for the absent token; whatever was sent
is judged as in the default mode.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete

from tempest_fastapi_sdk import AsyncDatabaseManager, register_exception_handlers
from tempest_fastapi_sdk.api import (
    make_bearer_token_dependency,
    make_jwt_user_dependency,
)
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import JWTUtils

EMAIL: str = "ana@example.com"

SOURCES: list[str] = ["header", "cookie"]
"""Where the access token travels; both must be judged the same way."""


class _OptionalUser(BaseUserModel):
    __tablename__ = "optional_dep_users"


_OptionalUserToken = make_user_token_model(
    user_table="optional_dep_users",
    tablename="optional_dep_user_tokens",
    class_name="_OptionalUserToken",
)


@dataclass(frozen=True, slots=True)
class Stack:
    """The service under test and the account the tokens name.

    Attributes:
        db (AsyncDatabaseManager): The database.
        service (UserAuthService): Delivers tokens in cookies and in the body.
        user (BaseUserModel): The account.
        access (str): A valid access token of it.
    """

    db: AsyncDatabaseManager
    service: UserAuthService
    user: BaseUserModel
    access: str

    @property
    def expired(self) -> str:
        """An access token of the account that expired a minute ago.

        Returns:
            str: The signed token.
        """
        return self.service.jwt.encode(
            {"sub": str(self.user.id), "typ": "access"},
            ttl=timedelta(minutes=-1),
        )


@pytest.fixture
async def stack() -> AsyncIterator[Stack]:
    """Yield a service with one active account."""
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    service = UserAuthService(
        db=db,
        user_model=_OptionalUser,
        token_model=_OptionalUserToken,
        auth_settings=AuthSettings(
            _env_file=None, AUTH_AUTO_ACTIVATE=True, AUTH_TOKEN_DELIVERY="both"
        ),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
    )
    async with db.get_session_context() as session:
        user, _ = await service.signup(
            session, email=EMAIL, password="strong-pass-12-chars"
        )
        access, _ = service.issue_jwt_pair(user)
    try:
        yield Stack(db=db, service=service, user=user, access=access)
    finally:
        await db.disconnect()


async def view(
    dependency: Callable[..., Any],
    *,
    token: str | None = None,
    source: str = "header",
) -> Response:
    """Read a public page whose content depends on who asks.

    Args:
        dependency (Callable[..., Any]): The user dependency under test.
        token (str | None): The access token to send, if any.
        source (str): ``"header"`` or ``"cookie"``.

    Returns:
        Response: ``{"viewer": <email or None>}``, or the error envelope.
    """
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/page")
    async def page(viewer: Any = Depends(dependency)) -> dict[str, str | None]:
        """Say who the dependency resolved.

        Args:
            viewer (Any): The user, or ``None`` for a visitor.

        Returns:
            dict[str, str | None]: The viewer's e-mail.
        """
        return {"viewer": None if viewer is None else viewer.email}

    headers: dict[str, str] = {}
    if token is not None:
        headers = (
            {"Authorization": f"Bearer {token}"}
            if source == "header"
            else {"Cookie": f"access_token={token}"}
        )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://t"
    ) as client:
        return await client.get("/page", headers=headers)


OUTCOMES: dict[str, dict[str, tuple[int, str | None]]] = {
    "none": {
        "default": (401, "UNAUTHORIZED"),
        "optional": (200, None),
        "soft": (200, None),
    },
    "valid": {
        "default": (200, EMAIL),
        "optional": (200, EMAIL),
        "soft": (200, EMAIL),
    },
    "expired": {
        "default": (401, "TOKEN_EXPIRED"),
        "optional": (401, "TOKEN_EXPIRED"),
        "soft": (200, None),
    },
    "invalid": {
        "default": (401, "INVALID_TOKEN"),
        "optional": (401, "INVALID_TOKEN"),
        "soft": (200, None),
    },
    "deactivated": {
        "default": (403, "ACCOUNT_INACTIVE"),
        "optional": (403, "ACCOUNT_INACTIVE"),
        "soft": (200, None),
    },
    "deleted": {
        "default": (401, "UNAUTHORIZED"),
        "optional": (401, "UNAUTHORIZED"),
        "soft": (200, None),
    },
}
"""The table of ``docs/recipes/auth-flow/current-user.md``: status, then the
viewer's e-mail of a ``200`` or the ``code`` of a refusal."""

MODES: list[str] = ["default", "optional", "soft"]


class TestTheThreeModes:
    """What each mode answers to each kind of token, wherever it travels."""

    @pytest.mark.parametrize("source", SOURCES)
    @pytest.mark.parametrize("mode", MODES)
    @pytest.mark.parametrize("case", list(OUTCOMES))
    async def test_outcome(
        self, stack: Stack, case: str, mode: str, source: str
    ) -> None:
        async with stack.db.get_session_context() as session:
            if case == "deactivated":
                account = await stack.service.get_user(stack.user.id, session)
                account.is_active = False
            if case == "deleted":
                await session.execute(delete(_OptionalUser))
        token = {"none": None, "expired": stack.expired, "invalid": "not-a-jwt"}.get(
            case, stack.access
        )

        response = await view(
            stack.service.current_user_dependency(
                soft=mode == "soft", optional=mode == "optional"
            ),
            token=token,
            source=source,
        )

        status, answer = OUTCOMES[case][mode]
        body = response.json()
        assert response.status_code == status
        assert body["viewer" if status == 200 else "code"] == answer


class TestOptional:
    """What the table does not show."""

    async def test_an_expired_token_carries_the_challenge(self, stack: Stack) -> None:
        response = await view(
            stack.service.current_user_dependency(optional=True), token=stack.expired
        )
        assert response.headers["WWW-Authenticate"] == 'Bearer error="invalid_token"'

    async def test_an_emptied_cookie_is_a_visitor(self, stack: Stack) -> None:
        """``access_token=`` carries no token, as in the other modes."""
        response = await view(
            stack.service.current_user_dependency(optional=True),
            token="",
            source="cookie",
        )
        assert (response.status_code, response.json()) == (200, {"viewer": None})

    async def test_a_refresh_token_is_refused(self, stack: Stack) -> None:
        _, refresh = stack.service.issue_jwt_pair(stack.user)
        response = await view(
            stack.service.current_user_dependency(optional=True), token=refresh
        )
        assert response.status_code == 401

    async def test_require_active_false_serves_a_deactivated_account(
        self, stack: Stack
    ) -> None:
        async with stack.db.get_session_context() as session:
            account = await stack.service.get_user(stack.user.id, session)
            account.is_active = False
        response = await view(
            stack.service.current_user_dependency(optional=True, require_active=False),
            token=stack.access,
        )
        assert (response.status_code, response.json()) == (200, {"viewer": EMAIL})


class TestBothModesTogether:
    """The two contradict each other on an invalid token, so none is chosen."""

    async def test_service_dependency(self, stack: Stack) -> None:
        with pytest.raises(ValueError, match="soft"):
            stack.service.current_user_dependency(soft=True, optional=True)

    def test_factories(self) -> None:
        tokens = JWTUtils(secret="x" * 32)

        async def load(subject: str) -> str:
            """Return the subject.

            Args:
                subject (str): The token's subject.

            Returns:
                str: The same subject.
            """
            return subject

        with pytest.raises(ValueError, match="optional"):
            make_bearer_token_dependency(tokens, soft=True, optional=True)
        with pytest.raises(ValueError, match="optional"):
            make_jwt_user_dependency(tokens, load, soft=True, optional=True)


class TestTokenWithoutSubject:
    """A signed token that names nobody was still sent, so it is refused."""

    async def test_is_401(self) -> None:
        tokens = JWTUtils(secret="x" * 32)

        async def load(subject: str) -> None:
            """Decline every subject.

            Args:
                subject (str): The token's subject.
            """

        dependency = make_jwt_user_dependency(tokens, load, optional=True)
        response = await view(dependency, token=tokens.encode({"typ": "access"}))
        assert response.status_code == 401
