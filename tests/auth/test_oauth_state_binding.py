"""The OAuth callback is bound to the browser that started the flow.

Through 1.6.1 the state cookie was ``<provider>:<state>``, and ``state`` is
the value the provider echoes in the callback URL. Whoever read that URL in
any log (``code`` and ``state`` side by side) could rebuild the cookie, replay
a callback the victim's browser never completed and receive the victim's
session. The cookie now carries a nonce that never appears in a URL, and the
``state`` sent to the provider is its SHA-256 digest.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tempest_fastapi_sdk import BaseModel
from tests.auth.oauth_login_world import _client, _FakeClient, _profile, _service

STATE_COOKIE: str = "oauth_state"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


async def test_logged_callback_cannot_be_replayed_from_another_browser(
    session: AsyncSession,
) -> None:
    google = _FakeClient(_profile())
    async with _client(_service(), session, clients={"google": google}) as victim:
        redirect = await victim.get("/auth/oauth/google/login")
        state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
        victim.cookies.clear()
        refused = await victim.get(
            "/auth/oauth/google/callback",
            params={"code": "victim-code", "state": state},
        )
    assert refused.status_code == 401
    assert google.exchanged == []

    async with _client(_service(), session, clients={"google": google}) as attacker:
        attacker.cookies.set(STATE_COOKIE, f"google:{state}")
        replay = await attacker.get(
            "/auth/oauth/google/callback",
            params={"code": "victim-code", "state": state},
        )
    assert replay.status_code == 401
    assert google.exchanged == []


async def test_state_cookie_never_appears_in_the_authorize_url(
    session: AsyncSession,
) -> None:
    async with _client(_service(), session) as client:
        redirect = await client.get("/auth/oauth/google/login")
    location = redirect.headers["location"]
    cookie = redirect.cookies[STATE_COOKIE]
    provider, _, nonce = cookie.partition(":")
    assert provider == "google"
    assert nonce
    assert nonce not in location


async def test_the_browser_that_started_the_flow_completes_it(
    session: AsyncSession,
) -> None:
    google = _FakeClient(_profile())
    async with _client(_service(), session, clients={"google": google}) as client:
        redirect = await client.get("/auth/oauth/google/login")
        state = parse_qs(urlparse(redirect.headers["location"]).query)["state"][0]
        response = await client.get(
            "/auth/oauth/google/callback",
            params={"code": "the-code", "state": state},
        )
    assert response.status_code == 200, response.text
    assert google.exchanged == ["the-code"]
