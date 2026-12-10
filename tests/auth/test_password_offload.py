"""bcrypt runs off the event loop on every async login path (#950).

``PasswordUtils.hash`` / ``verify`` are pure CPU, about a quarter of a
second each at ``rounds=12``. Called straight from a coroutine, they
stalled every other request on the worker for the whole time: four
concurrent logins ran one after the other.

The check here is deterministic, not a timing threshold. ``verify`` and
``hash`` are replaced by versions that block their thread until a
heartbeat task on the event loop has ticked three times *after* the
bcrypt call started. Run in a worker thread, the heartbeat ticks and
opens the gate at once. Run on the loop thread, the heartbeat can never
tick, the gate times out, and the test records that the loop was frozen.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.admin import AdminAuthError, UserModelAuthBackend
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import BaseUserModel, make_user_token_model
from tempest_fastapi_sdk.exceptions import (
    PasswordTooLongException,
    UnauthorizedException,
)
from tempest_fastapi_sdk.sessions import MemorySessionStore, SessionAuth
from tempest_fastapi_sdk.settings import SessionSettings
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import PasswordUtils

PASSWORD: str = "strong-pass-12-chars"
GATE_TIMEOUT_SECONDS: float = 2.0
"""How long a gated bcrypt call waits for the heartbeat before giving up."""


class _OffloadUser(BaseUserModel):
    """User model for the offload tests."""

    __tablename__ = "offload_users"


_OffloadUserToken = make_user_token_model(
    user_table="offload_users",
    tablename="offload_user_tokens",
    class_name="_OffloadUserToken",
)


class _LoopProbe:
    """Gate bcrypt calls on a heartbeat that needs the event loop.

    Attributes:
        entered (threading.Event): Set when a gated bcrypt call starts.
        gate (threading.Event): Set by the heartbeat; releases the call.
        outcomes (list[bool]): One entry per gated call — ``True`` when
            the heartbeat opened the gate, ``False`` when it timed out
            because the loop was blocked.
    """

    def __init__(self) -> None:
        """Start with both events cleared and no outcomes."""
        self.entered: threading.Event = threading.Event()
        self.gate: threading.Event = threading.Event()
        self.outcomes: list[bool] = []

    def wait_for_loop(self) -> None:
        """Block the calling thread until the heartbeat opens the gate."""
        self.entered.set()
        self.outcomes.append(self.gate.wait(timeout=GATE_TIMEOUT_SECONDS))
        self.entered.clear()
        self.gate.clear()

    async def heartbeat(self) -> None:
        """Tick on the loop; open the gate three ticks after a call starts."""
        ticks = 0
        while True:
            await asyncio.sleep(0.001)
            if not self.entered.is_set():
                ticks = 0
                continue
            ticks += 1
            if ticks >= 3:
                self.gate.set()

    async def run(self, call: Callable[[], Awaitable[object]]) -> None:
        """Await ``call`` with the heartbeat running, swallowing refusals.

        Args:
            call (Callable[[], Awaitable[object]]): The async path under
                test.
        """
        beat = asyncio.create_task(self.heartbeat())
        try:
            await call()
        except (UnauthorizedException, AdminAuthError):
            pass
        finally:
            beat.cancel()


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> _LoopProbe:
    """Gate every ``PasswordUtils.hash`` / ``verify`` on the probe.

    Args:
        monkeypatch (pytest.MonkeyPatch): The patcher.

    Returns:
        _LoopProbe: The probe the gated calls report to.
    """
    loop_probe = _LoopProbe()
    real_hash = PasswordUtils.hash
    real_verify = PasswordUtils.verify

    def gated_hash(self: PasswordUtils, plain: str) -> str:
        """Wait for the heartbeat, then hash."""
        loop_probe.wait_for_loop()
        return real_hash(self, plain)

    def gated_verify(self: PasswordUtils, plain: str, hashed: str) -> bool:
        """Wait for the heartbeat, then verify."""
        loop_probe.wait_for_loop()
        return real_verify(self, plain, hashed)

    monkeypatch.setattr(PasswordUtils, "hash", gated_hash)
    monkeypatch.setattr(PasswordUtils, "verify", gated_verify)
    return loop_probe


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield one session over a fresh in-memory database.

    Yields:
        AsyncSession: The session.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as active:
        yield active
    await engine.dispose()


def _service() -> UserAuthService:
    """Build an auth service with a cheap bcrypt cost.

    Returns:
        UserAuthService: The service under test.
    """
    return UserAuthService(
        user_model=_OffloadUser,
        token_model=_OffloadUserToken,  # type: ignore[arg-type]
        auth_settings=AuthSettings(_env_file=None, AUTH_AUTO_ACTIVATE=True),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        passwords=PasswordUtils(rounds=4),
    )


class TestUserAuthServiceKeepsTheLoopFree:
    """``UserAuthService`` hashes and verifies in a worker thread."""

    async def test_login_success(
        self, session: AsyncSession, probe: _LoopProbe
    ) -> None:
        await _seed_without_gate(session, probe)
        service = _service()
        await probe.run(
            lambda: service.login(session, email="ana@example.com", password=PASSWORD)
        )
        assert probe.outcomes == [True]

    async def test_login_wrong_password(
        self, session: AsyncSession, probe: _LoopProbe
    ) -> None:
        await _seed_without_gate(session, probe)
        service = _service()
        await probe.run(
            lambda: service.login(session, email="ana@example.com", password="nope")
        )
        assert probe.outcomes == [True]

    async def test_login_unknown_account(
        self, session: AsyncSession, probe: _LoopProbe
    ) -> None:
        service = _service()
        await probe.run(
            lambda: service.login(session, email="ghost@example.com", password=PASSWORD)
        )
        assert probe.outcomes
        assert all(probe.outcomes)

    async def test_signup_hash(self, session: AsyncSession, probe: _LoopProbe) -> None:
        service = _service()
        await probe.run(
            lambda: service.signup(session, email="new@example.com", password=PASSWORD)
        )
        assert probe.outcomes == [True]


class TestSessionAuthKeepsTheLoopFree:
    """``SessionAuth.authenticate`` verifies in a worker thread."""

    async def test_known_and_unknown_account(
        self, session: AsyncSession, probe: _LoopProbe
    ) -> None:
        await _seed_without_gate(session, probe)
        auth = SessionAuth(
            user_model=_OffloadUser,
            store=MemorySessionStore(),
            settings=SessionSettings(SESSION_COOKIE_SECURE=False),
            passwords=PasswordUtils(rounds=4),
        )
        await probe.run(
            lambda: auth.authenticate(
                session, email="ana@example.com", password=PASSWORD
            )
        )
        await probe.run(
            lambda: auth.authenticate(
                session, email="ghost@example.com", password=PASSWORD
            )
        )
        assert len(probe.outcomes) >= 2
        assert all(probe.outcomes)


class TestAdminBackendKeepsTheLoopFree:
    """``UserModelAuthBackend.authenticate`` verifies in a worker thread."""

    async def test_known_and_unknown_account(
        self, session: AsyncSession, probe: _LoopProbe
    ) -> None:
        await _seed_without_gate(session, probe, is_admin=True)
        backend = UserModelAuthBackend(_OffloadUser)
        await probe.run(
            lambda: backend.authenticate(
                session, identifier="ana@example.com", password=PASSWORD
            )
        )
        await probe.run(
            lambda: backend.authenticate(
                session, identifier="ghost@example.com", password=PASSWORD
            )
        )
        assert len(probe.outcomes) >= 2
        assert all(probe.outcomes)


class TestAsyncVariantsMatchTheSyncOnes:
    """The ``*_async`` methods return what their sync twins return."""

    async def test_round_trip(self) -> None:
        passwords = PasswordUtils(rounds=4)
        hashed = await passwords.hash_async(PASSWORD)
        assert passwords.verify(PASSWORD, hashed)
        assert await passwords.verify_async(PASSWORD, hashed)
        assert not await passwords.verify_async("wrong", hashed)
        assert not await passwords.verify_async(PASSWORD, "not-a-hash")
        assert await passwords.dummy_verify_async(PASSWORD) is False

    async def test_hash_async_keeps_the_72_byte_refusal(self) -> None:
        with pytest.raises(PasswordTooLongException) as info:
            await PasswordUtils(rounds=4).hash_async("x" * 73)
        assert info.value.status_code == 422
        assert info.value.details == {"max_bytes": 72, "length_bytes": 73}


async def _seed_without_gate(
    session: AsyncSession, loop_probe: _LoopProbe, *, is_admin: bool = False
) -> None:
    """Seed the account, then forget the gated hash that stored it.

    Args:
        session (AsyncSession): The session.
        loop_probe (_LoopProbe): The probe to reset.
        is_admin (bool): Whether the account is an admin.
    """
    beat = asyncio.create_task(loop_probe.heartbeat())
    try:
        user = _OffloadUser(
            email="ana@example.com",
            hashed_password=await asyncio.to_thread(
                PasswordUtils(rounds=4).hash, PASSWORD
            ),
            is_active=True,
            is_admin=is_admin,
        )
        session.add(user)
        await session.commit()
    finally:
        beat.cancel()
    loop_probe.outcomes.clear()
