"""End-to-end tests for the account rules of the bundled social login.

Verified email before creation, proven local email before linking, the
``(provider, subject)`` key, the creation gate, the placeholder name,
cookie delivery, linked-account management and the refusal surfaces.
``AUTH_COOKIE_SECURE=False`` throughout, as in ``test_oauth_login.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlparse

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
from tempest_fastapi_sdk.api import OAuthError, OAuthTokens
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
from tempest_fastapi_sdk.exceptions import ConflictException
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tests.auth.oauth_login_world import (
    _PASSWORD,
    _client,
    _FakeClient,
    _login,
    _OAuthAccount,
    _OAuthUser,
    _profile,
    _service,
)


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


class TestCreationRequiresAVerifiedEmail:
    """An unknown identity creates an account only on a verified address.

    The created row owns the address from the start, so creating it from a
    claim the provider did not verify would let whoever controls that
    provider identity hold an account under someone else's email, and keep
    signing into it after the owner recovers it by password reset.
    """

    @pytest.mark.parametrize("verified", [False, None])
    async def test_an_unverified_email_creates_nothing(
        self, session: AsyncSession, verified: bool | None
    ) -> None:
        clients = {
            "google": _FakeClient(
                _profile(subject="attacker-sub", email_verified=verified)
            )
        }
        app = FastAPI()
        register_exception_handlers(app)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app.include_router(
            make_auth_router(
                _service(), session_factory=_factory, oauth_clients=clients
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await _login(client)
            assert response.status_code == 409, response.text
            assert response.json()["code"] == "OAUTH_EMAIL_UNVERIFIED"
            assert "access_token" not in response.json()
            signup = await client.post(
                "/auth/signup",
                json={"email": "ana@example.com", "password": _PASSWORD},
            )
        assert signup.status_code == 201, signup.text
        assert (await session.execute(select(_OAuthAccount))).scalars().first() is None
        users = (await session.execute(select(_OAuthUser))).scalars().all()
        assert [str(u.id) for u in users] == [signup.json()["user_id"]]

    async def test_a_verified_email_still_creates_the_account(
        self, session: AsyncSession
    ) -> None:
        async with _client(_service(), session) as client:
            response = await _login(client)
        assert response.status_code == 200, response.text


class TestLinkingRequiresAProvenLocalEmail:
    """An existing row absorbs an identity only if its owner proved the email.

    Linking requires ``email_verified_at``, which none of the three
    configurations below stamps: in each a registrant activates an address
    they cannot read, so a stranger who pre-registers it must not inherit
    its owner's first social login. The operator-activated case and the
    column's lifecycle live in ``tests/auth/test_email_verified_at.py``.
    """

    @pytest.mark.parametrize(
        ("overrides", "mailer"),
        [
            pytest.param({"AUTH_AUTO_ACTIVATE": True}, True, id="auto-activate"),
            pytest.param({"AUTH_AUTO_ACTIVATE": False}, False, id="no-mailer"),
            pytest.param(
                {
                    "AUTH_AUTO_ACTIVATE": False,
                    "AUTH_RETURN_TOKEN_IN_RESPONSE": True,
                },
                True,
                id="return-token",
            ),
        ],
    )
    async def test_a_pre_registered_account_is_not_linked(
        self,
        session: AsyncSession,
        overrides: dict[str, Any],
        mailer: bool,
    ) -> None:
        service = _service(
            AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=True,
            email=FakeEmailUtils() if mailer else None,
            **overrides,
        )
        app = FastAPI()
        register_exception_handlers(app)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                oauth_clients={"google": _FakeClient(_profile())},
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            signed_up = await client.post(
                "/auth/signup",
                json={"email": "ana@example.com", "password": _PASSWORD},
            )
            assert signed_up.status_code == 201, signed_up.text
            returned = signed_up.json()["activation_url"]
            if returned is not None:
                token = parse_qs(urlparse(returned).query)["token"][0]
                activated = await client.post(f"/auth/activate/{token}")
                assert activated.status_code == 200, activated.text
            response = await _login(client)
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "OAUTH_EMAIL_TAKEN"
        assert (await session.execute(select(_OAuthAccount))).scalars().first() is None


class TestTheIdentityIsTheKeyNotTheEmail:
    """A changed email at the provider does not fork the account."""

    async def test_same_subject_new_email_keeps_one_user(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            first = await _login(client)
        moved = {"google": _FakeClient(_profile(email="ana@newmail.example"))}
        async with _client(service, session, clients=moved) as client:
            second = await _login(client)
        assert first.json()["user_id"] == second.json()["user_id"]
        assert len((await session.execute(select(_OAuthUser))).scalars().all()) == 1


class TestAccountCreationGate:
    """``AUTH_OAUTH_ALLOW_ACCOUNT_CREATION`` and its fallback."""

    async def test_closed_signup_closes_the_social_door(
        self, session: AsyncSession
    ) -> None:
        service = _service(AUTH_SIGNUP_ENABLED=False)
        async with _client(service, session) as client:
            response = await _login(client)
        assert response.status_code == 403

    async def test_the_knob_reopens_it_explicitly(self, session: AsyncSession) -> None:
        service = _service(
            AUTH_SIGNUP_ENABLED=False,
            AUTH_OAUTH_ALLOW_ACCOUNT_CREATION=True,
        )
        async with _client(service, session) as client:
            response = await _login(client)
        assert response.status_code == 200

    async def test_the_knob_can_close_it_while_signup_stays_open(
        self, session: AsyncSession
    ) -> None:
        service = _service(
            AUTH_SIGNUP_ENABLED=True,
            AUTH_OAUTH_ALLOW_ACCOUNT_CREATION=False,
        )
        async with _client(service, session) as client:
            response = await _login(client)
        assert response.status_code == 403


class TestTheLocalizedPlaceholderName:
    """A provider that reports no name still yields a readable row."""

    async def test_defaults_to_portuguese(self, session: AsyncSession) -> None:
        clients = {"google": _FakeClient(_profile(name=None))}
        async with _client(_service(), session, clients=clients) as client:
            await _login(client)
        user = (await session.execute(select(_OAuthUser))).scalars().one()
        assert user.name == "Você"

    async def test_accept_language_picks_english(self, session: AsyncSession) -> None:
        clients = {"google": _FakeClient(_profile(name=None))}
        async with _client(_service(), session, clients=clients) as client:
            await _login(client, headers={"accept-language": "en-US"})
        user = (await session.execute(select(_OAuthUser))).scalars().one()
        assert user.name == "You"


class TestCookieDelivery:
    """The callback honours ``AUTH_TOKEN_DELIVERY``."""

    async def test_cookie_mode_omits_the_tokens_from_the_body(
        self, session: AsyncSession
    ) -> None:
        service = _service(delivery="cookie")
        async with _client(service, session) as client:
            response = await _login(client)
            assert response.json()["access_token"] is None
            assert client.cookies.get("access_token")

    async def test_both_mode_fills_body_and_cookies_at_once(
        self, session: AsyncSession
    ) -> None:
        """One registered redirect URI, so ``both`` cannot mean two routes."""
        service = _service(delivery="both")
        async with _client(service, session) as client:
            response = await _login(client)
            assert response.json()["access_token"]
            assert client.cookies.get("access_token")


class TestLinkedAccountManagement:
    """``GET /auth/oauth/accounts`` and its unlink counterpart."""

    async def test_password_only_account_lists_nothing(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        await service.signup(session, email="bob@example.com", password=_PASSWORD)
        await session.commit()
        async with _client(service, session) as client:
            token = (
                await client.post(
                    "/auth/login",
                    json={"email": "bob@example.com", "password": _PASSWORD},
                )
            ).json()["access_token"]
            response = await client.get(
                "/auth/oauth/accounts",
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 200
        assert response.json() == []

    async def test_lists_then_unlinks(self, session: AsyncSession) -> None:
        service = _service()
        async with _client(service, session) as client:
            token = (await _login(client)).json()["access_token"]
            auth = {"Authorization": f"Bearer {token}"}
            listed = await client.get("/auth/oauth/accounts", headers=auth)
            assert [row["provider"] for row in listed.json()] == ["google"]
            removed = await client.post(
                "/auth/oauth/accounts/unlink",
                json={"provider": "google"},
                headers=auth,
            )
            assert removed.status_code == 204
            again = await client.post(
                "/auth/oauth/accounts/unlink",
                json={"provider": "google"},
                headers=auth,
            )
        assert again.status_code == 404
        assert (await session.execute(select(_OAuthAccount))).scalars().first() is None


class TestProviderFailureSurfaces:
    """`OAuthError` reaches the caller as the 502 the recipe documents."""

    async def test_a_failing_exchange_answers_502(self, session: AsyncSession) -> None:
        """The problem is at the provider, so it is a gateway error.

        Reproduced rather than deduced: the status lives on the exception
        class, and whether it survives the trip out of a route body depends
        on ``register_exception_handlers`` being mounted, which is exactly
        what the recipe tells the reader to do.
        """

        class _Failing(_FakeClient):
            async def exchange_code(self, code: str) -> OAuthTokens:
                raise OAuthError(
                    message="token exchange failed (400)",
                    details={"body": "invalid_grant"},
                )

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_auth_router(
                _service(),
                session_factory=_factory,
                oauth_clients={"google": _Failing(_profile())},
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            response = await _login(client)

        assert response.status_code == 502
        assert response.json()["code"] == "OAUTH_ERROR"


class TestEveryRefusalIsIdentifiable:
    """Each refusal carries its own ``code``, not a shared generic one.

    The defect: "email already registered — sign in and link the
    provider" and "the provider did not verify this email" arrived as
    the same ``409 CONFLICT``, distinguishable only by an English
    sentence. They are opposite instructions to a person — the first has
    a next step, the second has none, by design — and the SDK localizes
    the rest of the auth flow, so matching on the message was never
    going to survive translation.
    """

    async def _codes(
        self,
        session: AsyncSession,
        *,
        clients: dict[str, Any] | None = None,
        service: UserAuthService | None = None,
        params: dict[str, str] | None = None,
        path: str = "/auth/oauth/google/callback",
    ) -> tuple[int, str]:
        """Drive a callback and return ``(status, code)``.

        Args:
            session (AsyncSession): The shared DB session.
            clients (dict[str, Any] | None): OAuth clients to register.
            service (UserAuthService | None): Service override.
            params (dict[str, str] | None): Query params replacing the
                ordinary ``code``/``state`` pair.
            path (str): Callback path to hit.

        Returns:
            tuple[int, str]: The HTTP status and the envelope ``code``.
        """

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_auth_router(
                service or _service(),
                session_factory=_factory,
                oauth_clients=clients
                if clients is not None
                else {"google": _FakeClient(_profile())},
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            redirect = await client.get("/auth/oauth/google/login")
            state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
            response = await client.get(
                path, params=params or {"code": "the-code", "state": state}
            )
        return response.status_code, response.json().get("code", "")

    async def test_the_two_conflicts_are_told_apart(
        self, session: AsyncSession
    ) -> None:
        """The pair the issue is about, asserted side by side."""
        taken_service = _service()
        await taken_service.signup(session, email="ana@example.com", password=_PASSWORD)
        await session.commit()
        taken = await self._codes(session, service=taken_service)

        linking_service = _service(AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=True)
        unverified = await self._codes(
            session,
            service=linking_service,
            clients={"google": _FakeClient(_profile(email_verified=None))},
        )

        assert taken == (409, "OAUTH_EMAIL_TAKEN")
        assert unverified == (409, "OAUTH_EMAIL_UNVERIFIED")
        assert taken[1] != unverified[1]

    async def test_registration_disabled_has_its_own_code(
        self, session: AsyncSession
    ) -> None:
        status, code = await self._codes(
            session, service=_service(AUTH_SIGNUP_ENABLED=False)
        )
        assert (status, code) == (403, "OAUTH_REGISTRATION_DISABLED")

    async def test_missing_email_has_its_own_code(self, session: AsyncSession) -> None:
        status, code = await self._codes(
            session, clients={"google": _FakeClient(_profile(email=None))}
        )
        assert (status, code) == (422, "OAUTH_EMAIL_MISSING")

    async def test_state_mismatch_has_its_own_code(self, session: AsyncSession) -> None:
        status, code = await self._codes(
            session, params={"code": "c", "state": "forged"}
        )
        assert (status, code) == (401, "OAUTH_STATE_MISMATCH")

    async def test_provider_denial_has_its_own_code(
        self, session: AsyncSession
    ) -> None:
        status, code = await self._codes(
            session, params={"error": "access_denied", "state": "whatever"}
        )
        assert (status, code) == (401, "OAUTH_PROVIDER_DENIED")

    async def test_unknown_provider_has_its_own_code(
        self, session: AsyncSession
    ) -> None:
        status, code = await self._codes(session, path="/auth/oauth/gitlab/callback")
        assert (status, code) == (404, "OAUTH_PROVIDER_NOT_CONFIGURED")

    async def test_unlinking_an_unlinked_provider_has_its_own_code(
        self, session: AsyncSession
    ) -> None:
        service = _service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                oauth_clients={"google": _FakeClient(_profile())},
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            token = (await _login(client)).json()["access_token"]
            response = await client.post(
                "/auth/oauth/accounts/unlink",
                json={"provider": "github"},
                headers={"Authorization": f"Bearer {token}"},
            )
        assert response.status_code == 404
        assert response.json()["code"] == "OAUTH_ACCOUNT_NOT_LINKED"

    async def test_the_old_base_classes_still_catch(
        self, session: AsyncSession
    ) -> None:
        """Backward compatibility: a consumer catching the base still does.

        Every new class subclasses the exception that used to be raised
        at that site, so ``except ConflictException`` keeps working.
        """
        service = _service()
        await service.signup(session, email="ana@example.com", password=_PASSWORD)
        await session.commit()
        with pytest.raises(ConflictException):
            await service.login_with_oauth(session, _profile(), locale="pt-BR")
