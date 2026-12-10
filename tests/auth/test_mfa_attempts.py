"""Tests for the MFA attempt limit, TOTP single use and step matching."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pyotp
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth.router import (
    MFA_THROTTLE_MAX_ATTEMPTS,
    MFA_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.exceptions import (
    TooManyRequestsException,
    UnauthorizedException,
)
from tempest_fastapi_sdk.utils import (
    AttemptThrottle,
    InMemoryThrottleBackend,
    TOTPHelper,
)
from tests.auth.mfa_world import (
    _enrolled,
    _make_user,
    _mfa_token,
    _MfaRecoveryCode,
    _MfaUser,
    _next_code,
    _router_app,
    _service,
    _wrong_code,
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


class TestMFAAttemptLimit:
    """``/auth/mfa/verify`` stops answering after too many wrong codes."""

    def test_default_budget(self) -> None:
        """The documented default is five wrong codes per fifteen minutes."""
        assert MFA_THROTTLE_MAX_ATTEMPTS == 5
        assert MFA_THROTTLE_WINDOW_SECONDS == 900

    async def test_sixth_attempt_is_429_even_with_the_right_code(
        self,
        session: AsyncSession,
    ) -> None:
        """Past the budget the code is not even looked at."""
        service = _service()
        _, secret = await _enrolled(service, session, email="limit@a.com")
        app = _router_app(service, session)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            token = await _mfa_token(c, "limit@a.com")
            wrong = _wrong_code(secret)
            for _ in range(MFA_THROTTLE_MAX_ATTEMPTS):
                r = await c.post(
                    "/auth/mfa/verify",
                    json={"mfa_token": token, "code": wrong},
                )
                assert r.status_code == 401, r.text
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": token, "code": _next_code(secret)},
            )
            assert r.status_code == 429, r.text
            assert r.json()["code"] == "MFA_THROTTLED"
            assert int(r.headers["Retry-After"]) > 0

            fresh = await _mfa_token(c, "limit@a.com")
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": fresh, "code": _next_code(secret)},
            )
        assert r.status_code == 429, r.text

    async def test_success_below_the_limit_works_and_resets(
        self,
        session: AsyncSession,
    ) -> None:
        """Four wrong codes then the right one log in and clear the count."""
        service = _service()
        user, secret = await _enrolled(service, session, email="below@a.com")
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=MFA_THROTTLE_MAX_ATTEMPTS,
            window_seconds=MFA_THROTTLE_WINDOW_SECONDS,
        )
        app = _router_app(service, session, mfa_throttle=throttle)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            token = await _mfa_token(c, "below@a.com")
            for _ in range(MFA_THROTTLE_MAX_ATTEMPTS - 1):
                r = await c.post(
                    "/auth/mfa/verify",
                    json={"mfa_token": token, "code": _wrong_code(secret)},
                )
                assert r.status_code == 401, r.text
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": token, "code": _next_code(secret)},
            )
        assert r.status_code == 200, r.text
        assert r.json()["access_token"]
        assert (await throttle.status(f"mfa:{user.id}")).attempts == 0

    async def test_custom_throttle_is_the_one_used(
        self,
        session: AsyncSession,
    ) -> None:
        """``mfa_throttle=`` replaces the default budget and backend."""
        service = _service()
        user, secret = await _enrolled(service, session, email="custom@a.com")
        backend = InMemoryThrottleBackend()
        throttle = AttemptThrottle(backend, max_attempts=1, window_seconds=60)
        app = _router_app(service, session, mfa_throttle=throttle)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            token = await _mfa_token(c, "custom@a.com")
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": token, "code": _wrong_code(secret)},
            )
            assert r.status_code == 401, r.text
            r = await c.post(
                "/auth/mfa/verify",
                json={"mfa_token": token, "code": _next_code(secret)},
            )
        assert r.status_code == 429, r.text
        assert int(r.headers["Retry-After"]) <= 60
        assert await backend.get(f"throttle:mfa:{user.id}") == "2"

    async def test_concurrent_guesses_cannot_overrun_the_budget(
        self,
        tmp_path: Path,
    ) -> None:
        """A burst gets ``max_attempts`` verdicts, the rest are refused.

        Each guess runs in its own session over a file database, so the
        verifications genuinely interleave at their ``await`` points.
        Counting only after a failed check would let every guess in the
        burst read "not blocked yet" first.
        """
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/mfa.db")
        async with engine.begin() as conn:
            await conn.run_sync(BaseModel.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        service = _service()
        async with factory() as setup:
            user, secret = await _enrolled(service, setup, email="burst@a.com")
        token = service.issue_mfa_token(user)
        wrong = _wrong_code(secret)
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=MFA_THROTTLE_MAX_ATTEMPTS,
            window_seconds=MFA_THROTTLE_WINDOW_SECONDS,
        )

        async def _guess() -> str:
            async with factory() as s:
                try:
                    await service.mfa_verify(
                        s,
                        mfa_token=token,
                        code=wrong,
                        recovery_code_model=_MfaRecoveryCode,
                        throttle=throttle,
                    )
                except TooManyRequestsException:
                    return "429"
                except UnauthorizedException:
                    return "401"
                return "200"

        outcomes = await asyncio.gather(*(_guess() for _ in range(20)))
        await engine.dispose()
        assert outcomes.count("401") == MFA_THROTTLE_MAX_ATTEMPTS
        assert outcomes.count("429") == 20 - MFA_THROTTLE_MAX_ATTEMPTS


class TestTOTPSingleUse:
    """A TOTP code buys one acceptance, even inside its drift window."""

    async def test_same_code_twice_is_refused(
        self,
        session: AsyncSession,
    ) -> None:
        """The replay fails although the code is still inside the window."""
        service = _service()
        user, secret = await _enrolled(service, session)
        code = _next_code(secret)
        await service.mfa_verify(
            session,
            mfa_token=service.issue_mfa_token(user),
            code=code,
            recovery_code_model=_MfaRecoveryCode,
        )
        await session.commit()
        assert TOTPHelper(issuer="x").verify(secret, code) is True
        with pytest.raises(UnauthorizedException):
            await service.mfa_verify(
                session,
                mfa_token=service.issue_mfa_token(user),
                code=code,
                recovery_code_model=_MfaRecoveryCode,
            )

    async def test_confirm_code_cannot_be_replayed_at_verify(
        self,
        session: AsyncSession,
    ) -> None:
        """The code that activated MFA is already spent."""
        service = _service()
        user = await _make_user(service, session)
        secret, _, _ = await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        code = pyotp.TOTP(secret).now()
        await service.mfa_confirm(session, user=user, code=code)
        await session.commit()
        with pytest.raises(UnauthorizedException):
            await service.mfa_verify(
                session,
                mfa_token=service.issue_mfa_token(user),
                code=code,
                recovery_code_model=_MfaRecoveryCode,
            )

    async def test_next_step_is_accepted_after(
        self,
        session: AsyncSession,
    ) -> None:
        """The replay is refused, the following step still logs in."""
        service = _service()
        user, secret = await _enrolled(service, session)
        now = int(time.time())
        totp = pyotp.TOTP(secret)
        with pytest.raises(UnauthorizedException):
            await service.mfa_verify(
                session,
                mfa_token=service.issue_mfa_token(user),
                code=totp.at(now),
                recovery_code_model=_MfaRecoveryCode,
            )
        verified = await service.mfa_verify(
            session,
            mfa_token=service.issue_mfa_token(user),
            code=totp.at(now + 30),
            recovery_code_model=_MfaRecoveryCode,
        )
        assert verified.totp_last_step == now // 30 + 1

    async def test_step_is_decided_by_the_row_not_the_loaded_object(
        self,
        tmp_path: Path,
    ) -> None:
        """Two sessions holding the same stale row get one acceptance.

        Both load the user before either writes, so both see
        ``totp_last_step`` unset in memory; only the conditional
        ``UPDATE`` can tell the second one the step is already gone.
        """
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/race.db")
        async with engine.begin() as conn:
            await conn.run_sync(BaseModel.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        service = _service()
        async with factory() as setup:
            user, secret = await _enrolled(service, setup)
        code = _next_code(secret)
        async with factory() as first, factory() as second:
            stale_a = await first.get(_MfaUser, user.id)
            stale_b = await second.get(_MfaUser, user.id)
            assert stale_a is not None and stale_b is not None
            assert await service._claim_totp_step(first, stale_a, code) is True
            await first.commit()
            assert await service._claim_totp_step(second, stale_b, code) is False
        await engine.dispose()

    async def test_disable_refuses_the_code_just_used_to_log_in(
        self,
        session: AsyncSession,
    ) -> None:
        """``disable`` spends from the same step counter as ``verify``."""
        service = _service()
        user, secret = await _enrolled(service, session)
        code = _next_code(secret)
        await service.mfa_verify(
            session,
            mfa_token=service.issue_mfa_token(user),
            code=code,
            recovery_code_model=_MfaRecoveryCode,
        )
        with pytest.raises(UnauthorizedException):
            await service.mfa_disable(
                session,
                user=user,
                password="strong-pass-12-chars",
                code=code,
                recovery_code_model=_MfaRecoveryCode,
            )
        assert user.totp_enabled_at is not None

    async def test_reenroll_resets_the_spent_step(
        self,
        session: AsyncSession,
    ) -> None:
        """Steps count against one secret; a new secret starts clean."""
        service = _service()
        user, secret = await _enrolled(service, session)
        assert user.totp_last_step is not None
        await service.mfa_disable(
            session,
            user=user,
            password="strong-pass-12-chars",
            code=_next_code(secret),
            recovery_code_model=_MfaRecoveryCode,
        )
        assert user.totp_last_step is None
        await service.mfa_enroll(
            session,
            user=user,
            recovery_code_model=_MfaRecoveryCode,
        )
        assert user.totp_last_step is None


class TestMatchingStep:
    """``TOTPHelper.matching_step`` names the step a code came from."""

    def test_returns_the_step_of_each_code_in_the_window(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Previous, current and next steps resolve to their own counter."""
        monkeypatch.setattr(time, "time", lambda: 1_700_000_015.0)
        helper = TOTPHelper(issuer="App")
        secret = helper.generate_secret()
        totp = pyotp.TOTP(secret)
        current = 1_700_000_015 // 30
        for offset in (-1, 0, 1):
            code = totp.generate_otp(current + offset)
            assert helper.matching_step(secret, code) == current + offset
        assert helper.matching_step(secret, totp.generate_otp(current + 2)) is None
        assert helper.matching_step(secret, totp.generate_otp(current - 2)) is None

    def test_outside_the_window_is_none(self) -> None:
        """A code two steps ahead is refused at ``window=1``."""
        helper = TOTPHelper(issuer="App")
        secret = helper.generate_secret()
        far = pyotp.TOTP(secret).at(int(time.time()) + 120)
        assert helper.matching_step(secret, far, window=1) is None

    def test_malformed_is_none(self) -> None:
        """Non-digits and the wrong length never reach the HMAC."""
        helper = TOTPHelper(issuer="App")
        secret = helper.generate_secret()
        assert helper.matching_step(secret, "abc") is None
        assert helper.matching_step(secret, "1234567") is None
