"""End-to-end tests for the bundled social-login endpoints.

The four routes ``AUTH_OAUTH_ENABLED`` mounts, the service method
behind them, and the three security rules that used to live only in the
prose of ``docs/recipes/oauth.md``:

* the callback compares ``state`` against the cookie the redirect set,
* an existing account is only claimed by email when the provider says
  it verified that address,
* the identity is keyed on ``(provider, subject)``, never on the email.

The load-bearing assertion is
:meth:`TestTheTokenIsTheBundledToken.test_access_token_passes_a_strict_type_check`.
Hand-rolled social login signs ``{"sub": ...}`` and nothing else, which
only survives ``token_type_allowed``'s legacy-compatibility branch — so
a service that has no legacy tokens and correctly sets ``strict=True``
breaks every Google login and no test notices, because none of that
path ran SDK code. Now it does.

``AUTH_COOKIE_SECURE=False`` throughout so httpx's cookie jar returns
the cookies over the test's plain-``http`` base URL, exactly as a real
browser drops a ``Secure`` cookie over HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import make_auth_router
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.token_types import (
    ACCESS_TOKEN_TYPE,
    token_type_allowed,
)
from tests.auth.oauth_login_world import (
    _PASSWORD,
    _client,
    _FakeClient,
    _login,
    _mailed_token,
    _OAuthAccount,
    _OAuthUser,
    _PlainUser,
    _PlainUserToken,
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


class TestMountingIsRefusedWithoutItsPrerequisites:
    """Every missing piece fails at construction, not at the first request."""

    async def test_routes_absent_when_the_switch_is_off(
        self, session: AsyncSession
    ) -> None:
        service = _service(AUTH_OAUTH_ENABLED=False)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        router = make_auth_router(service, session_factory=_factory)
        paths = {getattr(route, "path", "") for route in router.routes}
        assert not [p for p in paths if "oauth" in p]

    async def test_all_four_routes_mount_when_enabled(
        self, session: AsyncSession
    ) -> None:
        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        router = make_auth_router(
            _service(),
            session_factory=_factory,
            oauth_clients={"google": _FakeClient(_profile())},
        )
        paths = {getattr(route, "path", "") for route in router.routes}
        assert "/auth/oauth/{provider}/login" in paths
        assert "/auth/oauth/{provider}/callback" in paths
        assert "/auth/oauth/accounts" in paths
        assert "/auth/oauth/accounts/unlink" in paths

    async def test_no_client_is_refused(self, session: AsyncSession) -> None:
        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        with pytest.raises(RuntimeError, match="oauth_clients"):
            make_auth_router(_service(), session_factory=_factory)

    async def test_no_account_model_is_refused(self, session: AsyncSession) -> None:
        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        with pytest.raises(RuntimeError, match="oauth_account_model"):
            make_auth_router(
                _service(with_account_model=False),
                session_factory=_factory,
                oauth_clients={"google": _FakeClient(_profile())},
            )

    async def test_user_model_without_name_is_refused(
        self, session: AsyncSession
    ) -> None:
        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        with pytest.raises(RuntimeError, match="NameMixin"):
            make_auth_router(
                _service(user_model=_PlainUser, token_model=_PlainUserToken),
                session_factory=_factory,
                oauth_clients={"google": _FakeClient(_profile())},
            )


class TestTheRedirectHalf:
    """``GET /auth/oauth/{provider}/login``."""

    async def test_redirects_to_the_provider(self, session: AsyncSession) -> None:
        async with _client(_service(), session) as client:
            response = await client.get("/auth/oauth/google/login")
        assert response.status_code == 302
        assert response.headers["location"].startswith("https://idp.test/google/auth")

    async def test_sets_an_httponly_lax_state_cookie(
        self, session: AsyncSession
    ) -> None:
        async with _client(_service(), session) as client:
            response = await client.get("/auth/oauth/google/login")
        header = response.headers["set-cookie"]
        assert header.startswith("oauth_state=google:")
        assert "HttpOnly" in header
        assert "SameSite=lax" in header
        assert "Path=/auth" in header
        assert "Max-Age=600" in header

    async def test_the_ttl_setting_reaches_the_cookie(
        self, session: AsyncSession
    ) -> None:
        service = _service(AUTH_OAUTH_STATE_TTL_SECONDS=120)
        async with _client(service, session) as client:
            response = await client.get("/auth/oauth/google/login")
        assert "Max-Age=120" in response.headers["set-cookie"]

    async def test_lax_survives_a_strict_cookie_policy(
        self, session: AsyncSession
    ) -> None:
        """``Strict`` would withhold the cookie on the callback navigation.

        The provider returns the user with a cross-site top-level
        navigation. A ``Strict`` cookie is not sent there, so the state
        check the cookie exists for would fail on every single login.
        """
        service = _service(AUTH_COOKIE_SAMESITE="strict")
        async with _client(service, session) as client:
            response = await client.get("/auth/oauth/google/login")
        assert "SameSite=lax" in response.headers["set-cookie"]

    async def test_unknown_provider_is_404(self, session: AsyncSession) -> None:
        async with _client(_service(), session) as client:
            response = await client.get("/auth/oauth/gitlab/login")
        assert response.status_code == 404


class TestTheCallbackCreatesTheAccount:
    """First arrival of an unknown identity."""

    async def test_creates_an_active_user_from_the_profile(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            response = await _login(client)
        assert response.status_code == 200
        body = response.json()
        assert body["access_token"]
        assert body["refresh_token"]
        rows = (
            (
                await session.execute(
                    select(_OAuthUser).where(_OAuthUser.email == "ana@example.com")
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].is_active is True
        assert rows[0].name == "Ana Souza"

    async def test_stores_the_link_row(self, session: AsyncSession) -> None:
        async with _client(_service(), session) as client:
            await _login(client)
        links = (await session.execute(select(_OAuthAccount))).scalars().all()
        assert len(links) == 1
        assert links[0].provider == "google"
        assert links[0].subject == "sub-1"
        assert links[0].email_verified is True

    async def test_generated_password_satisfies_the_complexity_policy(
        self, session: AsyncSession
    ) -> None:
        """The account is created even with the strictest policy on.

        A generator drawing from a flat alphabet fails this roughly a
        quarter of the time; the failure would surface as a 422 from
        inside the callback about a password nobody typed.
        """
        service = _service(
            AUTH_PASSWORD_REQUIRE_COMPLEXITY=True,
            AUTH_PASSWORD_MIN_LENGTH=20,
        )
        for index in range(15):
            clients = {
                "google": _FakeClient(
                    _profile(subject=f"sub-{index}", email=f"p{index}@example.com")
                )
            }
            async with _client(service, session, clients=clients) as client:
                response = await _login(client)
            assert response.status_code == 200, response.text
        created = (await session.execute(select(_OAuthUser))).scalars().all()
        assert len(created) == 15

    async def test_a_second_login_reuses_the_same_row(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        async with _client(service, session) as client:
            first = await _login(client)
            second = await _login(client)
        assert first.json()["user_id"] == second.json()["user_id"]
        assert len((await session.execute(select(_OAuthUser))).scalars().all()) == 1
        assert len((await session.execute(select(_OAuthAccount))).scalars().all()) == 1


class TestTheTokenIsTheBundledToken:
    """The whole point of routing social login through the service."""

    async def test_access_token_passes_a_strict_type_check(
        self, session: AsyncSession
    ) -> None:
        """The claim set matches ``POST /auth/login``, ``typ`` included.

        A hand-rolled ``self.tokens.encode({"sub": str(user.id)})``
        carries no ``typ`` and is accepted only by
        ``token_type_allowed``'s legacy-compatibility branch — so a
        service that has no legacy tokens and sets ``strict=True``
        rejects every social login.
        """
        service = _service()
        async with _client(service, session) as client:
            response = await _login(client)
        payload = service.jwt.decode(response.json()["access_token"])
        assert payload["typ"] == ACCESS_TOKEN_TYPE
        assert payload["email"] == "ana@example.com"
        assert token_type_allowed(payload, [ACCESS_TOKEN_TYPE], strict=True)

    async def test_refresh_token_rotates_through_the_normal_endpoint(
        self, session: AsyncSession
    ) -> None:
        """The social session joins the rotation family, not a second scheme."""
        service = _service(with_refresh_model=True)
        async with _client(service, session) as client:
            issued = (await _login(client)).json()
            rotated = await client.post(
                "/auth/refresh",
                json={"refresh_token": issued["refresh_token"]},
            )
        assert rotated.status_code == 200
        assert rotated.json()["refresh_token"] != issued["refresh_token"]

    async def test_social_session_is_marked_ext_across_a_refresh(
        self, session: AsyncSession
    ) -> None:
        """``amr == ["ext"]`` on the login token and on the rotated one (#525)."""
        service = _service(with_refresh_model=True)
        async with _client(service, session) as client:
            issued = (await _login(client)).json()
            rotated = await client.post(
                "/auth/refresh",
                json={"refresh_token": issued["refresh_token"]},
            )
        assert service.jwt.decode(issued["access_token"])["amr"] == ["ext"]
        assert service.jwt.decode(rotated.json()["access_token"])["amr"] == ["ext"]

    async def test_logout_revokes_the_social_session(
        self, session: AsyncSession
    ) -> None:
        service = _service(with_refresh_model=True)
        async with _client(service, session) as client:
            issued = (await _login(client)).json()
            await client.post(
                "/auth/logout",
                json={"refresh_token": issued["refresh_token"]},
            )
            replay = await client.post(
                "/auth/refresh",
                json={"refresh_token": issued["refresh_token"]},
            )
        assert replay.status_code == 401


class TestTheStateCheck:
    """The rule that used to live only in a ``!!! danger`` admonition."""

    async def test_missing_cookie_is_rejected(self, session: AsyncSession) -> None:
        async with _client(_service(), session) as client:
            redirect = await client.get("/auth/oauth/google/login")
            state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
            client.cookies.clear()
            response = await client.get(
                "/auth/oauth/google/callback",
                params={"code": "c", "state": state},
            )
        assert response.status_code == 401

    async def test_wrong_state_is_rejected(self, session: AsyncSession) -> None:
        async with _client(_service(), session) as client:
            await client.get("/auth/oauth/google/login")
            response = await client.get(
                "/auth/oauth/google/callback",
                params={"code": "c", "state": "forged"},
            )
        assert response.status_code == 401

    async def test_a_state_minted_for_another_provider_is_rejected(
        self, session: AsyncSession
    ) -> None:
        """The cookie carries the provider, so states are not fungible."""
        clients = {
            "google": _FakeClient(_profile()),
            "github": _FakeClient(_profile(provider="github"), name="github"),
        }
        async with _client(_service(), session, clients=clients) as client:
            redirect = await client.get("/auth/oauth/github/login")
            state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
            response = await client.get(
                "/auth/oauth/google/callback",
                params={"code": "c", "state": state},
            )
        assert response.status_code == 401

    async def test_provider_reported_error_is_rejected(
        self, session: AsyncSession
    ) -> None:
        async with _client(_service(), session) as client:
            redirect = await client.get("/auth/oauth/google/login")
            state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
            response = await client.get(
                "/auth/oauth/google/callback",
                params={"error": "access_denied", "state": state},
            )
        assert response.status_code == 401


class TestTheEmailRules:
    """Email is required, and never silently claims an existing account."""

    async def test_a_provider_without_an_email_is_refused(
        self, session: AsyncSession
    ) -> None:
        clients = {"google": _FakeClient(_profile(email=None))}
        async with _client(_service(), session, clients=clients) as client:
            response = await _login(client)
        assert response.status_code == 422
        assert (await session.execute(select(_OAuthUser))).scalars().first() is None

    async def test_existing_email_is_a_conflict_by_default(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        await service.signup(session, email="ana@example.com", password=_PASSWORD)
        await session.commit()
        async with _client(service, session) as client:
            response = await _login(client)
        assert response.status_code == 409
        assert (await session.execute(select(_OAuthAccount))).scalars().first() is None

    async def test_verified_email_links_when_the_setting_allows_it(
        self, session: AsyncSession
    ) -> None:
        """A local account activated through the mailed link may be linked."""
        mail = FakeEmailUtils()
        service = _service(
            AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=True,
            AUTH_AUTO_ACTIVATE=False,
            email=mail,
        )
        async with _client(service, session) as client:
            signed_up = await client.post(
                "/auth/signup",
                json={"email": "ana@example.com", "password": _PASSWORD},
            )
            assert signed_up.status_code == 201, signed_up.text
            assert signed_up.json()["activation_url"] is None
            activated = await client.post(
                f"/auth/activate/{_mailed_token(mail)}",
            )
            assert activated.status_code == 200, activated.text
            response = await _login(client)
        assert response.status_code == 200, response.text
        assert response.json()["user_id"] == signed_up.json()["user_id"]
        assert len((await session.execute(select(_OAuthUser))).scalars().all()) == 1

    async def test_unverified_email_never_links(self, session: AsyncSession) -> None:
        """``email_verified=None`` is not a yes.

        The provider said nothing about the address. Treating silence
        as verification is what hands an attacker any account whose
        email they can guess.
        """
        service = _service(AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=True)
        await service.signup(session, email="ana@example.com", password=_PASSWORD)
        await session.commit()
        clients = {"google": _FakeClient(_profile(email_verified=None))}
        async with _client(service, session, clients=clients) as client:
            response = await _login(client)
        assert response.status_code == 409
