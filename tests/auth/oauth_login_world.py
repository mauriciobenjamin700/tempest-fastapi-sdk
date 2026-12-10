"""Models, fake provider client and helpers of the social-login tests.

Shared by the test modules split out of ``test_oauth_login.py`` (#1064). Not a
test module itself: the models register their tables once per process,
whichever split module the worker imports first.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
)

from tempest_fastapi_sdk.api import OAuthTokens, OAuthUser
from tempest_fastapi_sdk.auth import TokenDelivery, UserAuthService, make_auth_router
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    NameMixin,
    make_user_oauth_account_model,
    make_user_refresh_token_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.email import EmailUtils


class _OAuthUser(NameMixin, BaseUserModel):
    __tablename__ = "oauth_test_users"


class _PlainUser(BaseUserModel):
    __tablename__ = "oauth_plain_users"


_OAuthUserToken = make_user_token_model(
    user_table="oauth_test_users",
    tablename="oauth_test_user_tokens",
    class_name="_OAuthUserToken",
)


_OAuthAccount = make_user_oauth_account_model(
    user_table="oauth_test_users",
    tablename="oauth_test_accounts",
    class_name="_OAuthAccount",
)


_OAuthRefresh = make_user_refresh_token_model(
    user_table="oauth_test_users",
    tablename="oauth_test_refresh_tokens",
    class_name="_OAuthRefresh",
)


_PlainUserToken = make_user_token_model(
    user_table="oauth_plain_users",
    tablename="oauth_plain_user_tokens",
    class_name="_PlainUserToken",
)


_PASSWORD = "Str0ng-pass-12!"


class _FakeClient:
    """An :class:`~tempest_fastapi_sdk.api.OAuthClient` that never leaves the process.

    Records what it was asked to exchange so a test can assert the
    router actually called the provider, and returns a fixed profile.
    """

    def __init__(self, profile: OAuthUser, *, name: str = "google") -> None:
        """Initialize.

        Args:
            profile (OAuthUser): Identity ``fetch_user`` will return.
            name (str): Provider key this client answers to.
        """
        self.provider_name: str = name
        self.profile: OAuthUser = profile
        self.exchanged: list[str] = []

    def build_authorize_url(self, *, state: str, **extra: str) -> str:
        """Render a fake authorize URL carrying ``state``.

        Args:
            state (str): CSRF state to echo.
            **extra (str): Ignored.

        Returns:
            str: The fake provider's consent URL.
        """
        return f"https://idp.test/{self.provider_name}/auth?state={state}"

    async def exchange_code(self, code: str) -> OAuthTokens:
        """Record the code and return a fixed token bundle.

        Args:
            code (str): The authorization code.

        Returns:
            OAuthTokens: A fixed bundle.
        """
        self.exchanged.append(code)
        return OAuthTokens(access_token="provider-access", token_type="Bearer")

    async def fetch_user(self, tokens: OAuthTokens) -> OAuthUser:
        """Return the configured profile.

        Args:
            tokens (OAuthTokens): Ignored.

        Returns:
            OAuthUser: The configured identity.
        """
        return self.profile


def _profile(**overrides: Any) -> OAuthUser:
    """Build an ``OAuthUser`` with sensible defaults.

    Args:
        **overrides (Any): Field overrides.

    Returns:
        OAuthUser: The identity a provider would return.
    """
    fields: dict[str, Any] = {
        "provider": "google",
        "subject": "sub-1",
        "email": "ana@example.com",
        "email_verified": True,
        "name": "Ana Souza",
    }
    fields.update(overrides)
    return OAuthUser(**fields)


def _mailed_token(mail: FakeEmailUtils) -> str:
    """Pull the single-use token out of the last message the fake accepted.

    Args:
        mail (FakeEmailUtils): The mailer the service was built with.

    Returns:
        str: The plaintext token of the link in the message body.
    """
    found = re.search(r"token=([A-Za-z0-9_\-]+)", mail.outbox[-1].body)
    assert found is not None
    return found.group(1)


def _service(
    *,
    delivery: TokenDelivery = "bearer",
    with_account_model: bool = True,
    with_refresh_model: bool = False,
    user_model: type[BaseUserModel] = _OAuthUser,
    token_model: Any = _OAuthUserToken,
    email: EmailUtils | None = None,
    **auth_overrides: Any,
) -> UserAuthService:
    """Build a service wired for social login.

    Args:
        delivery (TokenDelivery): ``AUTH_TOKEN_DELIVERY``.
        with_account_model (bool): Whether to wire the link model.
        with_refresh_model (bool): Whether to wire DB-backed refresh.
        user_model (type[BaseUserModel]): The user table.
        token_model (Any): The one-time-token table.
        email (EmailUtils | None): The mailer; ``None`` wires none.
        **auth_overrides (Any): ``AuthSettings`` field overrides.
            ``AUTH_AUTO_ACTIVATE`` defaults to ``True`` here.

    Returns:
        UserAuthService: The configured service.
    """
    auth_overrides.setdefault("AUTH_OAUTH_ENABLED", True)
    auth_overrides.setdefault("AUTH_AUTO_ACTIVATE", True)
    auth = AuthSettings(
        _env_file=None,
        AUTH_TOKEN_DELIVERY=delivery,
        AUTH_COOKIE_SECURE=False,
        **auth_overrides,
    )
    return UserAuthService(
        user_model=user_model,
        token_model=token_model,
        auth_settings=auth,
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=email,
        oauth_account_model=_OAuthAccount if with_account_model else None,
        refresh_token_model=_OAuthRefresh if with_refresh_model else None,
    )


def _client(
    service: UserAuthService,
    session: AsyncSession,
    *,
    clients: dict[str, Any] | None = None,
) -> AsyncClient:
    """Mount the auth router on a throwaway app and return a test client.

    Args:
        service (UserAuthService): The configured service.
        session (AsyncSession): The session every request shares.
        clients (dict[str, Any] | None): OAuth clients to register.
            ``None`` registers one fake Google client.

    Returns:
        AsyncClient: A client bound to the app over ASGI.
    """

    async def _factory() -> AsyncIterator[AsyncSession]:
        yield session

    app = FastAPI()
    app.include_router(
        make_auth_router(
            service,
            session_factory=_factory,
            oauth_clients=clients
            if clients is not None
            else {"google": _FakeClient(_profile())},
        )
    )
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _login(
    client: AsyncClient,
    *,
    provider: str = "google",
    headers: dict[str, str] | None = None,
) -> Any:
    """Drive the redirect half and return the callback's response.

    Args:
        client (AsyncClient): The test client, whose cookie jar keeps
            the state cookie across the two calls exactly as a browser
            would.
        provider (str): Provider key.
        headers (dict[str, str] | None): Extra headers for the callback.

    Returns:
        Any: The callback response.
    """
    redirect = await client.get(f"/auth/oauth/{provider}/login")
    state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
    return await client.get(
        f"/auth/oauth/{provider}/callback",
        params={"code": "the-code", "state": state},
        headers=headers or {},
    )
