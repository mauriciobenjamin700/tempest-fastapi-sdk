"""The second factor holds under concurrency, a spent budget and re-confirmation.

Three gaps of the bundled TOTP flow (#1012), each reproduced against the
service or a FastAPI app over SQLite:

* A recovery code was read with ``SELECT`` and stamped ``used_at`` in
  Python afterwards. Two sessions that both read before either committed
  each accepted it. The stamp is now one conditional ``UPDATE`` whose row
  count is the verdict, like the refresh-token rotation.
* ``POST /auth/mfa/disable`` and ``POST /auth/mfa/confirm`` checked the
  code with no attempt budget, so a caller with an access token (and, for
  ``/disable``, the password) could walk the TOTP space. Both now spend
  the ``mfa_throttle`` of ``/auth/mfa/verify``, under the same per-account
  key.
* ``POST /auth/mfa/confirm`` accepted a code for a factor that was already
  active and answered with a pair stamped ``amr=["pwd", "otp"]``. It now
  refuses with ``409 MFA_ALREADY_ENROLLED``, as ``/auth/mfa/enroll`` does.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pyotp
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.auth import (
    MFAAlreadyEnrolledException,
    UserAuthService,
    make_auth_router,
)
from tempest_fastapi_sdk.auth.router import MFA_THROTTLE_MAX_ATTEMPTS
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    MFAMixin,
    make_user_recovery_code_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.exceptions import UnauthorizedException
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import AttemptThrottle, InMemoryThrottleBackend

PASSWORD: str = "strong-pass-12-chars"
WRONG_ATTEMPTS: int = 8
"""How many wrong codes each route is sent, as in the report of #1012."""


class _HardUser(MFAMixin, BaseUserModel):
    __tablename__ = "mfa_hard_users"


_HardUserToken = make_user_token_model(
    user_table="mfa_hard_users",
    tablename="mfa_hard_user_tokens",
    class_name="_HardUserToken",
)
_HardRecoveryCode = make_user_recovery_code_model(
    user_table="mfa_hard_users",
    tablename="mfa_hard_recovery_codes",
    class_name="_HardRecoveryCode",
)

TABLES = [
    _HardUser.__table__,
    _HardUserToken.__table__,
    _HardRecoveryCode.__table__,
]


@pytest.fixture
async def engine(tmp_path: Path) -> AsyncIterator[AsyncEngine]:
    """Yield an engine over a SQLite file, so two sessions are two connections.

    Args:
        tmp_path (Path): Directory for the SQLite file.

    Yields:
        AsyncEngine: The engine, disposed afterwards.
    """
    built = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mfa.db'}")
    async with built.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all, tables=TABLES)
    yield built
    await built.dispose()


@pytest.fixture
def maker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Return the session factory over ``engine``.

    Args:
        engine (AsyncEngine): The test engine.

    Returns:
        async_sessionmaker[AsyncSession]: Factory with ``expire_on_commit``
        off.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


def _service() -> UserAuthService:
    """Build a service with MFA on.

    Returns:
        UserAuthService: The service under test.
    """
    return UserAuthService(
        user_model=_HardUser,
        token_model=_HardUserToken,  # type: ignore[arg-type]
        auth_settings=AuthSettings(
            _env_file=None,
            AUTH_AUTO_ACTIVATE=True,
            AUTH_MFA_ENABLED=True,
            AUTH_MFA_ISSUER="Tempest Test",
        ),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
    )


def _wrong_code(secret: str) -> str:
    """Return a 6-digit code no step of the default drift window produces.

    Args:
        secret (str): The Base32 secret.

    Returns:
        str: A code that is wrong for ``window=1`` right now.
    """
    totp = pyotp.TOTP(secret)
    now = int(time.time())
    live = {totp.at(now + offset) for offset in (-60, -30, 0, 30, 60)}
    return next(f"{n:06d}" for n in range(1_000_000) if f"{n:06d}" not in live)


async def _pending(
    service: UserAuthService, session: AsyncSession
) -> tuple[Any, str, list[str]]:
    """Sign a user up and stage an enrollment, without confirming it.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The session to write through.

    Returns:
        tuple[Any, str, list[str]]: The user, the staged secret and the
        plaintext recovery codes.
    """
    user, _ = await service.signup(session, email="hard@a.com", password=PASSWORD)
    secret, _, codes = await service.mfa_enroll(
        session, user=user, recovery_code_model=_HardRecoveryCode
    )
    await session.commit()
    return user, secret, codes


async def _enrolled(
    service: UserAuthService, session: AsyncSession
) -> tuple[Any, str, list[str]]:
    """Sign a user up with MFA confirmed and committed.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The session to write through.

    Returns:
        tuple[Any, str, list[str]]: The user, the secret (its current step
        already spent) and the plaintext recovery codes.
    """
    user, secret, codes = await _pending(service, session)
    await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
    await session.commit()
    return user, secret, codes


def _app(
    service: UserAuthService,
    maker: async_sessionmaker[AsyncSession],
    *,
    mfa_throttle: AttemptThrottle | None = None,
) -> FastAPI:
    """Mount the bundled router, one session per request.

    Args:
        service (UserAuthService): The service under test.
        maker (async_sessionmaker[AsyncSession]): Session factory.
        mfa_throttle (AttemptThrottle | None): Forwarded to the factory.

    Returns:
        FastAPI: The app with the exception handlers registered.
    """

    async def _factory() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_auth_router(
            service,
            session_factory=_factory,
            recovery_code_model=_HardRecoveryCode,
            mfa_throttle=mfa_throttle,
        )
    )
    return app


async def _bearer(
    service: UserAuthService, maker: async_sessionmaker[AsyncSession], user: Any
) -> dict[str, str]:
    """Issue a password-only pair for ``user`` and return its bearer header.

    This is the token a session opened before the factor existed still
    holds until its access token expires.

    Args:
        service (UserAuthService): The service under test.
        maker (async_sessionmaker[AsyncSession]): Session factory.
        user (Any): The account.

    Returns:
        dict[str, str]: The ``Authorization`` header.
    """
    async with maker() as session:
        access, _ = await service.issue_token_pair(session, user)
        await session.commit()
    return {"Authorization": f"Bearer {access}"}


class TestRecoveryCodeIsSpentOnce:
    """Two sessions racing on one recovery code: one wins, one is refused."""

    async def test_concurrent_sessions_accept_it_once(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        service = _service()
        async with maker() as setup:
            user, _, codes = await _enrolled(service, setup)
        code = codes[0]

        async def _reauth(session: AsyncSession) -> bool:
            try:
                await service.reauthenticate(
                    session,
                    user=user,
                    current_password=PASSWORD,
                    code=code,
                    recovery_code_model=_HardRecoveryCode,
                )
            except UnauthorizedException:
                await session.rollback()
                return False
            await session.commit()
            return True

        async with maker() as first, maker() as second:
            await service.reauthenticate(
                first,
                user=user,
                current_password=PASSWORD,
                code=code,
                recovery_code_model=_HardRecoveryCode,
            )
            racing = asyncio.create_task(_reauth(second))
            await asyncio.sleep(0.2)
            await first.commit()
            second_accepted = await racing

        assert second_accepted is False
        async with maker() as check:
            rows = (
                (
                    await check.execute(
                        select(_HardRecoveryCode).where(
                            _HardRecoveryCode.used_at.is_not(None)
                        )
                    )
                )
                .scalars()
                .all()
            )
        assert len(rows) == 1

    async def test_sequential_reuse_is_still_refused(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """Control: the single-session refusal that already held."""
        service = _service()
        async with maker() as session:
            user, _, codes = await _enrolled(service, session)
            await service.reauthenticate(
                session,
                user=user,
                current_password=PASSWORD,
                code=codes[1],
                recovery_code_model=_HardRecoveryCode,
            )
            await session.commit()
            with pytest.raises(UnauthorizedException):
                await service.reauthenticate(
                    session,
                    user=user,
                    current_password=PASSWORD,
                    code=codes[1],
                    recovery_code_model=_HardRecoveryCode,
                )


class TestDisableSpendsTheBudget:
    """``/auth/mfa/disable`` answers ``429`` once the MFA budget is spent."""

    async def test_wrong_codes_reach_429(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        service = _service()
        async with maker() as session:
            user, secret, _ = await _enrolled(service, session)
        headers = await _bearer(service, maker, user)
        wrong = _wrong_code(secret)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker)), base_url="http://t"
        ) as client:
            statuses = [
                (
                    await client.post(
                        "/auth/mfa/disable",
                        json={"password": PASSWORD, "code": wrong},
                        headers=headers,
                    )
                ).status_code
                for _ in range(WRONG_ATTEMPTS)
            ]
        assert statuses == [401] * MFA_THROTTLE_MAX_ATTEMPTS + [429] * (
            WRONG_ATTEMPTS - MFA_THROTTLE_MAX_ATTEMPTS
        )

    async def test_budget_is_shared_with_verify(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """A spent ``mfa:<user_id>`` key blocks ``/disable`` with the right code."""
        service = _service()
        async with maker() as session:
            user, _, codes = await _enrolled(service, session)
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=1, window_seconds=60
        )
        await throttle.hit(f"mfa:{user.id}")
        await throttle.hit(f"mfa:{user.id}")
        headers = await _bearer(service, maker, user)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker, mfa_throttle=throttle)),
            base_url="http://t",
        ) as client:
            r = await client.post(
                "/auth/mfa/disable",
                json={"password": PASSWORD, "code": codes[0]},
                headers=headers,
            )
        assert r.status_code == 429, r.text
        assert r.json()["code"] == "MFA_THROTTLED"

    async def test_wrong_password_spends_no_code_budget(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """The password is checked before the budget is touched."""
        service = _service()
        async with maker() as session:
            user, _, _ = await _enrolled(service, session)
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=5, window_seconds=60
        )
        headers = await _bearer(service, maker, user)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker, mfa_throttle=throttle)),
            base_url="http://t",
        ) as client:
            statuses = [
                (
                    await client.post(
                        "/auth/mfa/disable",
                        json={"password": "wrong-pass-12-chars", "code": "000000"},
                        headers=headers,
                    )
                ).status_code
                for _ in range(WRONG_ATTEMPTS)
            ]
        assert statuses == [401] * WRONG_ATTEMPTS
        assert (await throttle.status(f"mfa:{user.id}")).attempts == 0

    async def test_right_code_disables_and_clears_the_key(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        service = _service()
        async with maker() as session:
            user, _, codes = await _enrolled(service, session)
        throttle = AttemptThrottle(
            InMemoryThrottleBackend(), max_attempts=5, window_seconds=60
        )
        await throttle.hit(f"mfa:{user.id}")
        headers = await _bearer(service, maker, user)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker, mfa_throttle=throttle)),
            base_url="http://t",
        ) as client:
            r = await client.post(
                "/auth/mfa/disable",
                json={"password": PASSWORD, "code": codes[0]},
                headers=headers,
            )
        assert r.status_code == 204, r.text
        assert (await throttle.status(f"mfa:{user.id}")).attempts == 0


class TestConfirmIsGuarded:
    """``/auth/mfa/confirm`` refuses an active factor and spends the budget."""

    async def test_wrong_codes_on_a_pending_enrollment_reach_429(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        service = _service()
        async with maker() as session:
            user, secret, _ = await _pending(service, session)
        headers = await _bearer(service, maker, user)
        wrong = _wrong_code(secret)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker)), base_url="http://t"
        ) as client:
            statuses = [
                (
                    await client.post(
                        "/auth/mfa/confirm", json={"code": wrong}, headers=headers
                    )
                ).status_code
                for _ in range(WRONG_ATTEMPTS)
            ]
        assert statuses == [401] * MFA_THROTTLE_MAX_ATTEMPTS + [429] * (
            WRONG_ATTEMPTS - MFA_THROTTLE_MAX_ATTEMPTS
        )

    async def test_active_factor_is_refused_with_409(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """A valid unspent code on an active factor mints no ``otp`` session."""
        service = _service()
        async with maker() as session:
            user, secret, _ = await _enrolled(service, session)
        headers = await _bearer(service, maker, user)
        next_code = pyotp.TOTP(secret).at(int(time.time()) + 30)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker)), base_url="http://t"
        ) as client:
            r = await client.post(
                "/auth/mfa/confirm", json={"code": next_code}, headers=headers
            )
        assert r.status_code == 409, r.text
        assert r.json()["code"] == "MFA_ALREADY_ENROLLED"
        assert r.json().get("access_token") is None

    async def test_service_refuses_before_touching_the_step(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        service = _service()
        async with maker() as session:
            user, secret, _ = await _enrolled(service, session)
            spent = user.totp_last_step
            with pytest.raises(MFAAlreadyEnrolledException):
                await service.mfa_confirm(
                    session,
                    user=user,
                    code=pyotp.TOTP(secret).at(int(time.time()) + 30),
                )
            await session.refresh(user)
            assert user.totp_last_step == spent

    async def test_pending_enrollment_still_confirms(
        self, maker: async_sessionmaker[AsyncSession]
    ) -> None:
        """Control: the first confirm still answers with an MFA pair."""
        service = _service()
        async with maker() as session:
            user, secret, _ = await _pending(service, session)
        headers = await _bearer(service, maker, user)
        async with AsyncClient(
            transport=ASGITransport(app=_app(service, maker)), base_url="http://t"
        ) as client:
            r = await client.post(
                "/auth/mfa/confirm",
                json={"code": pyotp.TOTP(secret).now()},
                headers=headers,
            )
        assert r.status_code == 200, r.text
        claims = service.jwt.decode(r.json()["access_token"])
        assert "otp" in claims["amr"]


class _LegacyDisableService(UserAuthService):
    """An override written before ``mfa_disable`` took ``throttle``."""

    async def mfa_disable(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        password: str,
        code: str,
        recovery_code_model: Any,
    ) -> None:
        """Forward to the base method without a budget.

        Args:
            session (AsyncSession): The request session.
            user (BaseUserModel): The caller.
            password (str): The account password.
            code (str): The TOTP or recovery code.
            recovery_code_model (Any): The recovery-code model.
        """
        await super().mfa_disable(
            session,
            user=user,
            password=password,
            code=code,
            recovery_code_model=recovery_code_model,
        )


class TestOverrideWithoutThrottle:
    """An override without ``throttle`` keeps working and is named in the log."""

    async def test_router_warns_and_still_disables(
        self,
        maker: async_sessionmaker[AsyncSession],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        service = _LegacyDisableService(
            user_model=_HardUser,
            token_model=_HardUserToken,  # type: ignore[arg-type]
            auth_settings=AuthSettings(
                _env_file=None,
                AUTH_AUTO_ACTIVATE=True,
                AUTH_MFA_ENABLED=True,
                AUTH_MFA_ISSUER="Tempest Test",
            ),
            jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
            email=None,
        )
        async with maker() as session:
            user, _, codes = await _enrolled(service, session)
        headers = await _bearer(service, maker, user)
        with caplog.at_level("WARNING"):
            app = _app(service, maker)
        assert "_LegacyDisableService.mfa_confirm() or mfa_disable()" in caplog.text
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as client:
            r = await client.post(
                "/auth/mfa/disable",
                json={"password": PASSWORD, "code": codes[0]},
                headers=headers,
            )
        assert r.status_code == 204, r.text
