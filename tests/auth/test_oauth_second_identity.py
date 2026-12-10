"""A second identity of a provider the account already links is refused with 409.

With ``AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL`` on, a callback carrying a new
``subject`` whose verified e-mail belongs to an account that already links
an identity of the **same** provider used to reach the ``INSERT`` of the
link row and break ``UNIQUE(user_id, provider)``: an ``IntegrityError`` in
the log and a ``500`` to the client on every attempt (#1017). The service
now checks the existing link first and answers ``409 OAUTH_EMAIL_TAKEN``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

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
from tempest_fastapi_sdk.auth import UserAuthService, make_auth_router
from tempest_fastapi_sdk.exceptions import OAuthEmailTakenException
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tests.auth.oauth_login_world import (
    _FakeClient,
    _login,
    _OAuthAccount,
    _profile,
    _service,
)


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session over an in-memory SQLite with every table.

    Yields:
        AsyncSession: The session the app and the assertions share.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


def _linking_service() -> UserAuthService:
    """Build a service that links by verified e-mail.

    Linking needs an activation that proves the mailbox, so auto-activation
    is off and a mailer is wired.

    Returns:
        UserAuthService: The configured service.
    """
    return _service(
        AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL=True,
        AUTH_AUTO_ACTIVATE=False,
        email=FakeEmailUtils(),
    )


def _app(
    service: UserAuthService, session: AsyncSession, client: _FakeClient
) -> FastAPI:
    """Mount the auth router with the exception handlers registered.

    Args:
        service (UserAuthService): The configured service.
        session (AsyncSession): The session every request shares.
        client (_FakeClient): The Google client, whose profile the test
            swaps between callbacks.

    Returns:
        FastAPI: The app.
    """

    async def _factory() -> AsyncIterator[AsyncSession]:
        yield session

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_auth_router(
            service, session_factory=_factory, oauth_clients={"google": client}
        )
    )
    return app


class TestSecondIdentityOfALinkedProvider:
    async def test_callback_answers_409_not_500(self, session: AsyncSession) -> None:
        service = _linking_service()
        google = _FakeClient(_profile(subject="sub-A"))
        app = _app(service, session, google)
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://t",
        ) as client:
            first = await _login(client)
            assert first.status_code == 200, first.text
            google.profile = _profile(subject="sub-B")
            second = await _login(client)
        assert second.status_code == 409, second.text
        assert second.json()["code"] == "OAUTH_EMAIL_TAKEN"
        links = (await session.execute(select(_OAuthAccount))).scalars().all()
        assert [link.subject for link in links] == ["sub-A"]

    async def test_service_raises_before_the_insert(
        self, session: AsyncSession
    ) -> None:
        service = _linking_service()
        user, _, _ = await service.login_with_oauth(
            session, _profile(subject="sub-A"), locale="en"
        )
        user_id = user.id
        await session.commit()
        with pytest.raises(OAuthEmailTakenException) as caught:
            await service.login_with_oauth(
                session, _profile(subject="sub-B"), locale="en"
            )
        assert caught.value.details == {
            "email": "ana@example.com",
            "provider": "google",
        }
        await session.rollback()
        links = (await session.execute(select(_OAuthAccount))).scalars().all()
        assert [(link.user_id, link.subject) for link in links] == [(user_id, "sub-A")]

    async def test_the_linked_identity_still_signs_in(
        self, session: AsyncSession
    ) -> None:
        """Control: the original ``subject`` keeps resolving to its account."""
        service = _linking_service()
        user, _, _ = await service.login_with_oauth(
            session, _profile(subject="sub-A"), locale="en"
        )
        await session.commit()
        again, _, _ = await service.login_with_oauth(
            session, _profile(subject="sub-A"), locale="en"
        )
        assert again.id == user.id

    async def test_another_provider_still_links(self, session: AsyncSession) -> None:
        """Control: the refusal is per provider, not per account."""
        service = _linking_service()
        user, _, _ = await service.login_with_oauth(
            session, _profile(subject="sub-A"), locale="en"
        )
        await session.commit()
        linked, _, _ = await service.login_with_oauth(
            session,
            _profile(provider="github", subject="gh-1"),
            locale="en",
        )
        assert linked.id == user.id
