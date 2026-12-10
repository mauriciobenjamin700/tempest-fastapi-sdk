"""Tests for ``UserAuthService``: signup, password policy, activation, login.

Also password reset and password change.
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
from tempest_fastapi_sdk.exceptions import (
    ConflictException,
    InvalidTokenException,
    UnauthorizedException,
    ValidationException,
)
from tempest_fastapi_sdk.utils import password as _password_module
from tests.auth.service_world import (
    _service,
    _service_complexity,
    _service_minlen,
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


class TestSignup:
    async def test_creates_user_with_hashed_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user, activation = await service.signup(
            session,
            email="ANA@example.com",
            password="strong-pass-12-chars",
        )
        assert user.email == "ana@example.com"  # normalized lowercase
        assert user.hashed_password != "strong-pass-12-chars"
        assert user.is_active is False
        assert activation is not None
        assert "token=" in activation.url

    async def test_auto_activate_returns_no_token(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, activation = await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        assert user.is_active is True
        assert activation is None

    async def test_duplicate_email_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        await service.signup(
            session,
            email="dup@b.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        with pytest.raises(ConflictException):
            await service.signup(
                session,
                email="dup@b.com",
                password="strong-pass-12-chars",
            )

    async def test_short_password_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        with pytest.raises(ValidationException):
            await service.signup(
                session,
                email="a@b.com",
                password="short",
            )


class TestPasswordPolicy:
    """AUTH_PASSWORD_MIN_LENGTH is the single source of truth."""

    async def test_setting_floor_of_8_accepts_8_char_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_minlen(8)
        user, _ = await service.signup(
            session,
            email="floor8@a.com",
            password="abcdefgh",  # exactly 8
        )
        assert user.email == "floor8@a.com"

    async def test_floor_is_fully_customizable_below_8(
        self,
        session: AsyncSession,
    ) -> None:
        # ge=1 on the setting → a project can demand as few as 4 chars.
        service = _service_minlen(4)
        user, _ = await service.signup(
            session,
            email="floor4@a.com",
            password="abcd",  # exactly 4
        )
        assert user.email == "floor4@a.com"
        with pytest.raises(ValidationException):
            await service.signup(
                session,
                email="floor4-short@a.com",
                password="abc",  # 3 < 4
            )

    async def test_router_honors_floor_of_4(
        self,
        session: AsyncSession,
    ) -> None:
        # Regression: schema must not pin a min above the configured
        # floor — a 4-char password must reach the (min=4) service.
        service = _service_minlen(4)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/signup",
                json={"email": "router4@a.com", "password": "abcd"},
            )
        assert r.status_code == 201, r.text

    async def test_setting_floor_of_8_rejects_7_char_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_minlen(8)
        with pytest.raises(ValidationException):
            await service.signup(
                session,
                email="short7@a.com",
                password="abcdefg",  # 7
            )

    async def test_raised_floor_rejects_password_below_it(
        self,
        session: AsyncSession,
    ) -> None:
        # 12 chars passes the schema's 8-char floor but the service
        # enforces the configured 16.
        service = _service_minlen(16)
        with pytest.raises(ValidationException):
            await service.signup(
                session,
                email="needs16@a.com",
                password="only-twelve!",  # 12
            )

    async def test_complexity_off_accepts_simple_password(
        self,
        session: AsyncSession,
    ) -> None:
        # Default: any password of the right length passes.
        service = _service_minlen(8)
        user, _ = await service.signup(
            session,
            email="simple@a.com",
            password="abcdefghij",  # all lowercase, no symbols
        )
        assert user.email == "simple@a.com"

    async def test_complexity_on_accepts_compliant_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_complexity()
        user, _ = await service.signup(
            session,
            email="compliant@a.com",
            password="Abcdefghij1!",  # lower + upper + digit + special
        )
        assert user.email == "compliant@a.com"

    @pytest.mark.parametrize(
        ("password", "missing"),
        [
            ("abcdefghij1!", "uppercase"),  # no uppercase
            ("ABCDEFGHIJ1!", "lowercase"),  # no lowercase
            ("Abcdefghij!?", "digit"),  # no digit
            ("Abcdefghij12", "special"),  # no special char
        ],
    )
    async def test_complexity_on_rejects_missing_class(
        self,
        session: AsyncSession,
        password: str,
        missing: str,
    ) -> None:
        service = _service_complexity()
        with pytest.raises(ValidationException) as exc:
            await service.signup(
                session,
                email=f"{missing}@a.com",
                password=password,
            )
        assert missing in exc.value.details["missing_classes"]

    async def test_complexity_on_still_enforces_length_first(
        self,
        session: AsyncSession,
    ) -> None:
        # Too short trips the length check before complexity.
        service = _service_complexity()
        with pytest.raises(ValidationException) as exc:
            await service.signup(
                session,
                email="tooshort@a.com",
                password="Ab1!",  # complex but only 4 chars
            )
        assert exc.value.details.get("min_length") == 12

    async def test_complexity_on_forces_minimum_floor_of_8(
        self,
        session: AsyncSession,
    ) -> None:
        # Configured floor 4, but complexity mode raises it to 8.
        service = _service_complexity(minlen=4)
        with pytest.raises(ValidationException) as exc:
            await service.signup(
                session,
                email="weak@a.com",
                password="Ab1!",  # complex, 4 chars — below the forced 8
            )
        assert exc.value.details.get("min_length") == 8
        # An 8-char complex password is accepted under the forced floor.
        user, _ = await service.signup(
            session,
            email="ok8@a.com",
            password="Abcdef1!",  # 8, all four classes
        )
        assert user.email == "ok8@a.com"

    async def test_router_honors_lowered_floor(
        self,
        session: AsyncSession,
    ) -> None:
        # Regression: the SPA schema must not hardcode 12 — an 8-char
        # password must reach the (min=8) service and succeed (201),
        # not be rejected at the Pydantic layer (422).
        service = _service_minlen(8)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/signup",
                json={"email": "router8@a.com", "password": "abcdefgh"},
            )
        assert r.status_code == 201, r.text


class TestActivate:
    async def test_consumes_token_and_activates_user(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        _user, activation = await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        assert activation is not None

        activated = await service.activate(session, token=activation.token)
        assert activated.is_active is True

    async def test_reused_token_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        _user, activation = await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        assert activation is not None

        await service.activate(session, token=activation.token)
        with pytest.raises(InvalidTokenException):
            await service.activate(session, token=activation.token)

    async def test_unknown_token_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        with pytest.raises(InvalidTokenException):
            await service.activate(session, token="nope-never-issued")


class TestLogin:
    async def test_valid_credentials_returns_user(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        user = await service.login(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        assert user.email == "a@b.com"
        assert user.last_login_at is not None

    async def test_wrong_password_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        with pytest.raises(UnauthorizedException):
            await service.login(
                session,
                email="a@b.com",
                password="wrong-pass-12-chars",
            )

    async def test_inactive_user_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        with pytest.raises(UnauthorizedException):
            await service.login(
                session,
                email="a@b.com",
                password="strong-pass-12-chars",
            )

    async def test_unknown_email_pays_one_bcrypt_check(
        self,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An unknown address costs the same bcrypt check as a wrong password.

        Returning before any hashing made the response time tell a caller
        which addresses are registered.
        """
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        calls: list[str] = []
        real_checkpw = _password_module._bcrypt.checkpw

        def _counting_checkpw(plain: bytes, hashed: bytes) -> bool:
            calls.append("checkpw")
            return bool(real_checkpw(plain, hashed))

        monkeypatch.setattr(_password_module._bcrypt, "checkpw", _counting_checkpw)
        with pytest.raises(UnauthorizedException):
            await service.login(
                session,
                email="a@b.com",
                password="wrong-pass-12-chars",
            )
        assert calls == ["checkpw"]
        calls.clear()
        with pytest.raises(UnauthorizedException) as missing:
            await service.login(
                session,
                email="nobody@b.com",
                password="wrong-pass-12-chars",
            )
        assert calls == ["checkpw"]
        assert missing.value.message == "invalid email or password"

    async def test_inactive_user_pays_one_bcrypt_check(
        self,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        service = _service()
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        calls: list[str] = []
        real_checkpw = _password_module._bcrypt.checkpw

        def _counting_checkpw(plain: bytes, hashed: bytes) -> bool:
            calls.append("checkpw")
            return bool(real_checkpw(plain, hashed))

        monkeypatch.setattr(_password_module._bcrypt, "checkpw", _counting_checkpw)
        with pytest.raises(UnauthorizedException):
            await service.login(
                session,
                email="a@b.com",
                password="strong-pass-12-chars",
            )
        assert calls == ["checkpw"]


class TestPasswordReset:
    async def test_request_reset_returns_token_when_user_exists(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        token = await service.request_password_reset(session, email="a@b.com")
        assert token is not None
        assert "token=" in token.url

    async def test_request_reset_returns_none_for_unknown_email(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        token = await service.request_password_reset(
            session,
            email="ghost@nowhere.example",
        )
        assert token is None

    async def test_confirm_reset_rotates_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        await service.signup(
            session,
            email="a@b.com",
            password="strong-pass-12-chars",
        )
        token = await service.request_password_reset(session, email="a@b.com")
        assert token is not None

        await service.confirm_password_reset(
            session,
            token=token.token,
            new_password="brand-new-pass-12",
        )
        # Old password no longer works
        with pytest.raises(UnauthorizedException):
            await service.login(
                session,
                email="a@b.com",
                password="strong-pass-12-chars",
            )
        # New password works
        await service.login(
            session,
            email="a@b.com",
            password="brand-new-pass-12",
        )


class TestChangePassword:
    async def test_rotates_when_current_password_correct(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="chg@b.com",
            password="strong-pass-12-chars",
        )
        await service.change_password(
            session,
            user=user,
            current_password="strong-pass-12-chars",
            new_password="brand-new-pass-12",
        )
        # Old password no longer works; the new one does.
        with pytest.raises(UnauthorizedException):
            await service.login(
                session, email="chg@b.com", password="strong-pass-12-chars"
            )
        await service.login(session, email="chg@b.com", password="brand-new-pass-12")

    async def test_rejects_wrong_current_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="chg2@b.com",
            password="strong-pass-12-chars",
        )
        with pytest.raises(UnauthorizedException):
            await service.change_password(
                session,
                user=user,
                current_password="wrong-password",
                new_password="brand-new-pass-12",
            )

    async def test_rejects_weak_new_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="chg3@b.com",
            password="strong-pass-12-chars",
        )
        with pytest.raises(ValidationException):
            await service.change_password(
                session,
                user=user,
                current_password="strong-pass-12-chars",
                new_password="short",
            )

    async def test_endpoint_changes_password_with_bearer_token(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="chgep@b.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        access, _ = service.issue_jwt_pair(user)

        async def _factory() -> AsyncIterator[AsyncSession]:
            yield session

        app = FastAPI()
        app.include_router(make_auth_router(service, session_factory=_factory))
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://t"
        ) as c:
            r = await c.post(
                "/auth/password-change",
                json={
                    "current_password": "strong-pass-12-chars",
                    "new_password": "brand-new-pass-12",
                },
                headers={"Authorization": f"Bearer {access}"},
            )
        assert r.status_code == 200, r.text
        assert r.json()["access_token"]
        # The new password now authenticates.
        await service.login(session, email="chgep@b.com", password="brand-new-pass-12")

    async def test_endpoint_requires_authentication(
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
                "/auth/password-change",
                json={
                    "current_password": "x",
                    "new_password": "brand-new-pass-12",
                },
            )
        assert r.status_code in (401, 403), r.text
