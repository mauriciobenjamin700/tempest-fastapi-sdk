"""Tests for the MFA routes of ``make_auth_router``."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pyotp
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import MFAAlreadyEnrolledException, make_auth_router
from tests.auth.mfa_world import (
    _make_user,
    _MfaRecoveryCode,
    _next_code,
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


class TestMFARouter:
    async def test_login_returns_mfa_token_when_enrolled(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session, email="router-mfa@a.com")
        secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await session.commit()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/login",
                json={
                    "email": "router-mfa@a.com",
                    "password": "strong-pass-12-chars",
                },
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["mfa_required"] is True
            assert body["access_token"] is None
            assert body["mfa_token"]

            # Step 2: exchange mfa_token + code for the JWT pair.
            r2 = await c.post(
                "/auth/mfa/verify",
                json={
                    "mfa_token": body["mfa_token"],
                    "code": _next_code(secret),
                },
            )
        assert r2.status_code == 200, r2.text
        body2 = r2.json()
        assert body2["access_token"]
        assert body2["refresh_token"]
        assert body2["mfa_required"] is False

    async def test_enroll_requires_bearer_then_confirms(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session, email="enroll-flow@a.com")
        access, _ = service.issue_jwt_pair(user)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            # Without a token → 401.
            r = await c.post("/auth/mfa/enroll")
            assert r.status_code == 401

            r = await c.post(
                "/auth/mfa/enroll",
                headers={"Authorization": f"Bearer {access}"},
                json={"current_password": "strong-pass-12-chars"},
            )
            assert r.status_code == 200, r.text
            secret = r.json()["secret"]

            r2 = await c.post(
                "/auth/mfa/confirm",
                headers={"Authorization": f"Bearer {access}"},
                json={"code": pyotp.TOTP(secret).now()},
            )
        assert r2.status_code == 200, r2.text

    async def test_disable_endpoint_clears_mfa(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session, email="router-disable@a.com")
        secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await session.commit()
        access, _ = service.issue_jwt_pair(user)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/mfa/disable",
                headers={"Authorization": f"Bearer {access}"},
                json={
                    "password": "strong-pass-12-chars",
                    "code": _next_code(secret),
                },
            )
        assert r.status_code == 204, r.text
        assert user.totp_enabled_at is None

    async def test_verify_endpoint_rejects_bad_token(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": "not-a-jwt", "code": "123456"},
            )
        assert r.status_code == 401, r.text

    async def test_confirm_endpoint_requires_bearer(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/auth/mfa/confirm", json={"code": "123456"})
        assert r.status_code == 401

    async def test_mfa_endpoints_not_mounted_when_disabled(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(mfa_enabled=False)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/auth/mfa/enroll")
        assert r.status_code == 404

    async def test_enabled_without_recovery_model_raises(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(mfa_enabled=True)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        with pytest.raises(RuntimeError):
            make_auth_router(service, session_factory=_factory)


class TestMFAEnrollOnActiveAccount:
    """A bearer token alone must never switch off an active second factor.

    ``/mfa/enroll`` once required only the access token. Before the guard, a
    second enroll on an account with MFA already active wiped every
    recovery code and reset ``totp_enabled_at`` to ``None``, so whoever
    held a stolen access token could disable MFA without the password or
    a TOTP code, the two proofs ``/mfa/disable`` demands.
    """

    async def test_token_alone_cannot_disable_mfa_through_enroll(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        await _make_user(service, session, email="reenroll@a.com")

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(
            make_auth_router(
                service,
                session_factory=_factory,
                recovery_code_model=_MfaRecoveryCode,
            )
        )
        credentials: dict[str, str] = {
            "email": "reenroll@a.com",
            "password": "strong-pass-12-chars",
        }
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post("/auth/login", json=credentials)
            assert r.status_code == 200, r.text
            bearer = {"Authorization": f"Bearer {r.json()['access_token']}"}

            r = await c.post(
                "/auth/mfa/enroll",
                headers=bearer,
                json={"current_password": credentials["password"]},
            )
            assert r.status_code == 200, r.text
            secret = r.json()["secret"]
            r = await c.post(
                "/auth/mfa/confirm",
                headers=bearer,
                json={"code": pyotp.TOTP(secret).now()},
            )
            assert r.status_code == 200, r.text

            r = await c.post(
                "/auth/mfa/enroll",
                headers=bearer,
                json={"current_password": credentials["password"]},
            )
            assert r.status_code == 409, r.text
            assert r.json()["code"] == "MFA_ALREADY_ENROLLED"

            r = await c.post("/auth/login", json=credentials)
        assert r.status_code == 200, r.text
        assert r.json()["mfa_required"] is True
        assert r.json()["access_token"] is None

    async def test_refused_enroll_keeps_factor_and_recovery_codes(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session)
        secret, _, codes = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await session.commit()
        enabled_at = user.totp_enabled_at

        with pytest.raises(MFAAlreadyEnrolledException) as excinfo:
            await service.mfa_enroll(
                session,
                user=user,
                recovery_code_model=_MfaRecoveryCode,
            )
        assert excinfo.value.status_code == 409
        assert user.totp_secret == secret
        assert user.totp_enabled_at == enabled_at
        assert await service._verify_mfa_code(session, user, codes[0], _MfaRecoveryCode)

    async def test_refused_even_with_kill_switch_off(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session)
        secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await session.commit()
        with pytest.raises(MFAAlreadyEnrolledException):
            await _service(mfa_enabled=False).mfa_enroll(
                session,
                user=user,
                recovery_code_model=_MfaRecoveryCode,
            )

    async def test_disable_then_enroll_rotates(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user = await _make_user(service, session)
        secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await service.mfa_disable(
            session,
            user=user,
            password="strong-pass-12-chars",
            code=_next_code(secret),
            recovery_code_model=_MfaRecoveryCode,
        )
        new_secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        assert new_secret != secret
        assert user.totp_enabled_at is None
