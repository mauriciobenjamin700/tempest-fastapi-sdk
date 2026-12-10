"""Tests for ``UserAuthService`` edge cases and current-user resolution.

Also the password upper bound.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.exceptions import (
    InvalidTokenException,
    NotFoundException,
    ValidationException,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tests.auth.service_world import (
    _backend_service,
    _db_service,
    _FakeEmail,
    _named_service,
    _service,
    _service_minlen,
    _TestUser,
    _TestUserToken,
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


class TestServiceEdgeCases:
    """Non-happy-path branches of UserAuthService."""

    async def test_signup_writes_name_when_model_has_column(
        self,
        session: AsyncSession,
    ) -> None:
        service = _named_service()
        user, _ = await service.signup(
            session,
            email="named@a.com",
            password="strong-pass-12-chars",
            name="Ana Silva",
        )
        assert user.name == "Ana Silva"

    async def test_activate_token_for_deleted_user_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user, activation = await service.signup(
            session,
            email="ghost-activate@a.com",
            password="strong-pass-12-chars",
        )
        assert activation is not None
        await session.delete(user)
        await session.flush()
        with pytest.raises(InvalidTokenException):
            await service.activate(session, token=activation.token)

    async def test_confirm_reset_for_deleted_user_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="ghost-reset@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(session, email="ghost-reset@a.com")
        assert token is not None
        await session.delete(user)
        await session.flush()
        with pytest.raises(InvalidTokenException, match="missing user"):
            await service.confirm_password_reset(
                session,
                token=token.token,
                new_password="brand-new-pass-12",
            )

    async def test_peek_token_for_deleted_user_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        from tempest_fastapi_sdk.db.user_token_model import UserTokenPurposeEnum

        service = _backend_service(auto_activate=True)
        user, _ = await service.signup(
            session,
            email="ghost-peek@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        token = await service.request_password_reset(session, email="ghost-peek@a.com")
        assert token is not None
        await session.delete(user)
        await session.flush()
        with pytest.raises(NotFoundException):
            await service.peek_token(
                session,
                token=token.token,
                purpose=UserTokenPurposeEnum.PASSWORD_RESET,
            )

    async def test_expired_token_rejected(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        _user, activation = await service.signup(
            session,
            email="expired@a.com",
            password="strong-pass-12-chars",
        )
        assert activation is not None
        # Backdate the token so the expiry check trips.
        record = (await session.execute(select(_TestUserToken))).scalars().first()
        assert record is not None
        record.expires_at = datetime.now(UTC) - timedelta(hours=1)
        await session.flush()
        with pytest.raises(InvalidTokenException):
            await service.activate(session, token=activation.token)

    async def test_signup_sends_activation_email_when_wired(
        self,
        session: AsyncSession,
    ) -> None:
        fake = _FakeEmail()
        # return_token=False + real email → the send path runs.
        service = _named_service(email=fake, return_token=False)
        await service.signup(
            session,
            email="mailme@a.com",
            password="strong-pass-12-chars",
        )
        # Default locale is pt-BR, so the subject is localized.
        assert ("mailme@a.com", "Ative sua conta") in fake.sent

    async def test_request_reset_sends_email_and_returns_none(
        self,
        session: AsyncSession,
    ) -> None:
        fake = _FakeEmail()
        service = _named_service(email=fake, return_token=False)
        user, _ = await service.signup(
            session,
            email="resetmail@a.com",
            password="strong-pass-12-chars",
        )
        user.is_active = True
        await session.commit()
        token = await service.request_password_reset(session, email="resetmail@a.com")
        # Email wired + not returning token in response → returns None,
        # link delivered by email instead.
        assert token is None
        assert len(fake.sent) == 2  # activation + reset


class TestCurrentUserResolution:
    async def test_get_user_returns_persisted_user(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user, _ = await service.signup(
            session,
            email="who@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        resolved = await service.get_user(str(user.id), session)
        assert resolved.id == user.id
        assert resolved.email == "who@a.com"

    async def test_get_user_accepts_uuid_subject(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        user, _ = await service.signup(
            session,
            email="uuid@a.com",
            password="strong-pass-12-chars",
        )
        await session.commit()
        resolved = await service.get_user(user.id, session)
        assert resolved.id == user.id

    async def test_get_user_unknown_id_raises(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        with pytest.raises(NotFoundException):
            await service.get_user(
                "00000000-0000-0000-0000-000000000000",
                session,
            )

    async def test_get_user_malformed_subject_raises(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service()
        with pytest.raises(NotFoundException):
            await service.get_user("not-a-uuid", session)

    async def test_load_user_without_db_raises(self) -> None:
        service = _service()  # built without db=
        with pytest.raises(RuntimeError):
            await service.load_user("00000000-0000-0000-0000-000000000000")

    async def test_load_user_opens_own_session(self) -> None:
        db, service = await _db_service()
        try:
            async with db.get_session_context() as s:
                user, _ = await service.signup(
                    s,
                    email="self@a.com",
                    password="strong-pass-12-chars",
                )
                await s.commit()
                user_id = str(user.id)
            resolved = await service.load_user(user_id)
            assert resolved.email == "self@a.com"
        finally:
            await db.disconnect()

    async def test_current_user_dependency_end_to_end(self) -> None:
        db, service = await _db_service()
        try:
            async with db.get_session_context() as s:
                user, _ = await service.signup(
                    s,
                    email="bearer@a.com",
                    password="strong-pass-12-chars",
                )
                user.is_active = True
                await s.commit()
                await s.refresh(user)
            access, _ = service.issue_jwt_pair(user)

            get_current_user = service.current_user_dependency()

            app = FastAPI()

            @app.get("/me")
            async def me(current: Any = Depends(get_current_user)) -> dict[str, str]:
                return {"email": current.email}

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                ok = await client.get(
                    "/me", headers={"Authorization": f"Bearer {access}"}
                )
                assert ok.status_code == 200
                assert ok.json() == {"email": "bearer@a.com"}

                missing = await client.get("/me")
                assert missing.status_code == 401
        finally:
            await db.disconnect()

    async def test_current_user_attached_to_request_session(self) -> None:
        """The authenticated user is attached to the request-scoped session.

        Regression for ``InvalidRequestError: Instance is not persistent
        within this Session``: loading the user on a private auth session
        yielded a *detached* instance, so mutating it on the request's
        repository session never persisted (and ``refresh`` raised). The
        dependency now shares ``db.session_dependency`` with the route, so
        the user is live and a mutation commits.
        """
        db, service = await _db_service()
        try:
            async with db.get_session_context() as s:
                user, _ = await service.signup(
                    s,
                    email="attached@a.com",
                    password="strong-pass-12-chars",
                )
                user.is_active = True
                await s.commit()
                await s.refresh(user)
            user_id = user.id
            access, _ = service.issue_jwt_pair(user)

            get_current_user = service.current_user_dependency()
            app = FastAPI()

            @app.post("/deactivate")
            async def deactivate(
                current: Any = Depends(get_current_user),
                session: AsyncSession = Depends(db.session_dependency),
            ) -> dict[str, bool]:
                # The user is attached to this very request session: its
                # underlying sync Session is the dependency's shared one.
                same_session = inspect(current).session is session.sync_session
                current.is_active = False
                await session.commit()
                await session.refresh(current)  # would raise if detached
                return {"same_session": same_session}

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                resp = await client.post(
                    "/deactivate", headers={"Authorization": f"Bearer {access}"}
                )
                assert resp.status_code == 200
                assert resp.json() == {"same_session": True}

            # The mutation actually hit the database.
            async with db.get_session_context() as verify:
                reloaded = await service.get_user(user_id, verify)
                assert reloaded.is_active is False
        finally:
            await db.disconnect()

    async def test_current_user_without_db_raises(self) -> None:
        """``current_user_dependency`` needs ``db=`` to share its session."""
        service = _service()  # built without db=
        with pytest.raises(RuntimeError):
            service.current_user_dependency()

    async def test_current_user_dependency_soft_returns_none(self) -> None:
        db, service = await _db_service()
        try:
            get_current_user_or_none = service.current_user_dependency(soft=True)

            app = FastAPI()

            @app.get("/maybe")
            async def maybe(
                current: Any = Depends(get_current_user_or_none),
            ) -> dict[str, bool]:
                return {"anonymous": current is None}

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://t"
            ) as client:
                resp = await client.get("/maybe")
                assert resp.status_code == 200
                assert resp.json() == {"anonymous": True}
        finally:
            await db.disconnect()


class TestPasswordUpperBound:
    """A password past the hasher's limit is a 422, not a 500.

    bcrypt refuses anything over 72 UTF-8 bytes — ``hashpw`` raises
    ``ValueError`` — and with no upper bound in the policy that reached the
    unhandled-exception handler. Bytes, not characters: four per emoji.
    """

    async def test_signup_rejects_an_over_long_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_minlen(8)
        with pytest.raises(ValidationException) as exc:
            await service.signup(
                session,
                email="long@a.com",
                password="a" * 73,
            )
        assert exc.value.details["max_bytes"] == 72
        assert exc.value.details["length_bytes"] == 73

    async def test_the_boundary_is_accepted(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_minlen(8)
        user, _ = await service.signup(
            session,
            email="exactly72@a.com",
            password="a" * 72,
        )
        assert user.email == "exactly72@a.com"

    async def test_the_limit_counts_bytes_not_characters(
        self,
        session: AsyncSession,
    ) -> None:
        """19 four-byte emoji are 76 bytes — under 72 characters, over the limit."""
        service = _service_minlen(8)
        password = "🔒" * 19
        assert len(password) < 72
        with pytest.raises(ValidationException) as exc:
            await service.signup(
                session,
                email="emoji@a.com",
                password=password,
            )
        assert exc.value.details["length_bytes"] == 76

    async def test_password_change_rejects_an_over_long_password(
        self,
        session: AsyncSession,
    ) -> None:
        service = _service_minlen(8)
        user, _ = await service.signup(
            session,
            email="change-long@a.com",
            password="original-pass",
        )
        with pytest.raises(ValidationException):
            await service.change_password(
                session,
                user=user,
                current_password="original-pass",
                new_password="b" * 73,
            )

    async def test_a_raised_ceiling_is_honored(
        self,
        session: AsyncSession,
    ) -> None:
        """The bound is configuration, for a project that swaps the hasher."""
        auth = AuthSettings(
            AUTH_AUTO_ACTIVATE=True,
            AUTH_PASSWORD_MIN_LENGTH=8,
            AUTH_PASSWORD_MAX_BYTES=200,
        )
        service = UserAuthService(
            user_model=_TestUser,
            token_model=_TestUserToken,  # type: ignore[arg-type]
            auth_settings=auth,
            jwt_settings=JWTSettings(JWT_SECRET="x" * 32),
            email=None,
        )
        service._enforce_password_policy("a" * 150)
