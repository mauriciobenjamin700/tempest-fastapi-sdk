"""Tests for ``make_auth_router`` over ``UserAuthService``.

The JSON routes and the backend-only mode.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import make_auth_router
from tests.auth.service_world import (
    _backend_service,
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


class TestRouter:
    async def test_signup_endpoint_returns_activation_url(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/signup",
                json={
                    "email": "router@a.com",
                    "password": "strong-pass-12-chars",
                },
            )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["activation_required"] is True
        assert "token=" in body["activation_url"]
        assert body["access_token"] is None

    async def test_signup_endpoint_auto_activate_returns_tokens(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/signup",
                json={
                    "email": "auto@a.com",
                    "password": "strong-pass-12-chars",
                },
            )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["activation_required"] is False
        assert body["access_token"]
        assert body["refresh_token"]

    async def test_activate_endpoint_returns_tokens(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        _user, activation = await service.signup(
            session,
            email="activate-ep@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        assert activation is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(f"/auth/activate/{activation.token}")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["access_token"]
        assert body["refresh_token"]

    async def test_login_endpoint_returns_tokens_without_mfa(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="login-ep@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/login",
                json={
                    "email": "login-ep@a.com",
                    "password": "strong-pass-12-chars",
                },
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mfa_required"] is False
        assert body["access_token"]
        assert body["refresh_token"]
        assert body["mfa_token"] is None

    async def test_password_reset_confirm_endpoint_rotates_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="reset-confirm-ep@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(
            session,
            email="reset-confirm-ep@a.com",
        )
        await session.commit()
        assert token is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/confirm",
                json={
                    "token": token.token,
                    "new_password": "brand-new-pass-12",
                },
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["access_token"]
        assert body["refresh_token"]

    async def test_password_reset_request_returns_url_for_known_email(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(return_token=True)
        await service.signup(
            session,
            email="known-reset@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/request",
                json={"email": "known-reset@a.com"},
            )
        assert r.status_code == 202, r.text
        body = r.json()
        assert "matches an account" in body["message"]
        assert body["reset_url"] is not None
        assert "token=" in body["reset_url"]

    async def test_password_reset_request_never_leaks(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/request",
                json={"email": "ghost@nowhere.example"},
            )
        assert r.status_code == 202
        body = r.json()
        # Generic 202 always — no leak of "user not found".
        assert "matches an account" in body["message"]
        assert body["reset_url"] is None


class TestBackendOnlyMode:
    """Backend-only HTML pages (``AUTH_BACKEND_LINKS=True``)."""

    async def test_get_activate_renders_success_page(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service()
        _user, activation = await service.signup(
            session,
            email="be@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        assert activation is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get(f"/auth/activate/{activation.token}")
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/html")
        assert "Account activated" in r.text
        assert "https://app.example.com/login" in r.text

    async def test_get_activate_invalid_token_renders_error(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get("/auth/activate/this-is-not-a-real-token")
        assert r.status_code == 400
        assert "Activation failed" in r.text

    async def test_get_password_reset_renders_form(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service(auto_activate=True)
        await service.signup(
            session,
            email="reset@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(
            session,
            email="reset@a.com",
        )
        await session.commit()
        assert token is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get(f"/auth/password-reset/{token.token}")
        assert r.status_code == 200, r.text
        assert "Reset your password" in r.text
        assert f'action="/auth/password-reset/{token.token}"' in r.text

    async def test_get_password_reset_invalid_token_renders_error(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get("/auth/password-reset/bogus-token")
        assert r.status_code == 400
        assert "Password reset failed" in r.text

    async def test_post_password_reset_form_success(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service(auto_activate=True)
        await service.signup(
            session,
            email="postreset@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(
            session,
            email="postreset@a.com",
        )
        await session.commit()
        assert token is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                f"/auth/password-reset/{token.token}",
                data={
                    "new_password": "different-pass-12",
                    "confirm_password": "different-pass-12",
                },
            )
        assert r.status_code == 200, r.text
        assert "Password updated" in r.text

    async def test_post_password_reset_form_mismatch_rerenders_form(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service(auto_activate=True)
        await service.signup(
            session,
            email="mismatch@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(
            session,
            email="mismatch@a.com",
        )
        await session.commit()
        assert token is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                f"/auth/password-reset/{token.token}",
                data={
                    "new_password": "different-pass-12",
                    "confirm_password": "differentXXXXX-12",
                },
            )
        assert r.status_code == 400
        assert "Passwords do not match" in r.text

        # Token must not be consumed when the form is rejected.
        async def _factory2() -> AsyncIterator[AsyncSession]:
            yield session

        # Second submit with matching pair should succeed.
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r2 = await c.post(
                f"/auth/password-reset/{token.token}",
                data={
                    "new_password": "different-pass-12",
                    "confirm_password": "different-pass-12",
                },
            )
        assert r2.status_code == 200, r2.text

    async def test_post_password_reset_form_short_password_rerenders(
        self,
        session: AsyncSession,
    ) -> None:
        service = _backend_service(auto_activate=True)
        await service.signup(
            session,
            email="shortpw@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(session, email="shortpw@a.com")
        await session.commit()
        assert token is not None

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                f"/auth/password-reset/{token.token}",
                data={"new_password": "short", "confirm_password": "short"},
            )
        assert r.status_code == 400, r.text
        # Form is re-rendered (not the success page), token NOT consumed.
        assert f'action="/auth/password-reset/{token.token}"' in r.text

        # Token survived the rejected submit — a valid retry still works.
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r2 = await c.post(
                f"/auth/password-reset/{token.token}",
                data={
                    "new_password": "brand-new-pass-12",
                    "confirm_password": "brand-new-pass-12",
                },
            )
        assert r2.status_code == 200, r2.text
        assert "Password updated" in r2.text

    async def test_post_reset_form_mismatch_with_bad_token_renders_error(
        self,
        session: AsyncSession,
    ) -> None:
        # Passwords mismatch AND the token is invalid → the nested
        # peek_token fails and the error page is rendered (not the form).
        service = _backend_service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/bogus-token",
                data={
                    "new_password": "aaaaaaaaaaaa",
                    "confirm_password": "bbbbbbbbbbbb",
                },
            )
        assert r.status_code == 400, r.text
        assert "Password reset failed" in r.text

    async def test_post_reset_form_matching_with_bad_token_renders_error(
        self,
        session: AsyncSession,
    ) -> None:
        # Matching passwords but invalid token → confirm raises and the
        # error page is rendered.
        service = _backend_service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/bogus-token",
                data={
                    "new_password": "brand-new-pass-12",
                    "confirm_password": "brand-new-pass-12",
                },
            )
        assert r.status_code == 400, r.text
        assert "Password reset failed" in r.text

    async def test_post_reset_form_short_password_with_bad_token_renders_error(
        self,
        session: AsyncSession,
    ) -> None:
        # Matching but too-short password raises ValidationException; the
        # nested peek with the invalid token also fails → error page.
        service = _backend_service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-reset/bogus-token",
                data={"new_password": "short", "confirm_password": "short"},
            )
        assert r.status_code == 400, r.text
        assert "Password reset failed" in r.text

    async def test_get_activate_does_not_mount_when_backend_links_disabled(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()  # AUTH_BACKEND_LINKS default False

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.get("/auth/activate/anything")
        assert r.status_code == 405  # POST exists, GET not mounted
