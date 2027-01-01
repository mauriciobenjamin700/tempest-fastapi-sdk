"""Mail only to proven addresses, and the ways an account gets proven (#1332)."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel, register_exception_handlers
from tempest_fastapi_sdk.api import OAuthUser
from tempest_fastapi_sdk.auth import (
    EmailNotVerifiedException,
    UserAuthService,
    UserMailer,
    UserMailOutcomeEnum,
    make_auth_router,
    verified_email,
)
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    make_user_oauth_account_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.exceptions import UnauthorizedException
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tempest_fastapi_sdk.utils.datetime import utcnow

_PASSWORD = "Str0ng-pass-12!"
_EMAIL = "ana@example.com"


class _VrUser(BaseUserModel):
    __tablename__ = "vr_test_users"


_VrToken = make_user_token_model(
    user_table="vr_test_users",
    tablename="vr_test_user_tokens",
    class_name="_VrToken",
)
_VrAccount = make_user_oauth_account_model(
    user_table="vr_test_users",
    tablename="vr_test_accounts",
    class_name="_VrAccount",
)


@pytest.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def session(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with factory() as opened:
        yield opened


@pytest.fixture
def mail() -> FakeEmailUtils:
    return FakeEmailUtils()


def _service(mail: FakeEmailUtils | None, **overrides: Any) -> UserAuthService:
    """Build the service under test.

    Args:
        mail (FakeEmailUtils | None): The mailer.
        **overrides (Any): ``AuthSettings`` overrides.

    Returns:
        UserAuthService: The service.
    """
    return UserAuthService(
        user_model=_VrUser,
        token_model=_VrToken,
        auth_settings=AuthSettings(_env_file=None, **overrides),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=mail,
        oauth_account_model=_VrAccount,
    )


async def _user(
    session: AsyncSession, service: UserAuthService, **values: Any
) -> _VrUser:
    """Persist an active account with no proven address.

    Args:
        session (AsyncSession): The test session.
        service (UserAuthService): Hashes the password.
        **values (Any): Column overrides.

    Returns:
        _VrUser: The stored account.
    """
    fields: dict[str, Any] = {
        "email": _EMAIL,
        "hashed_password": service.passwords.hash(_PASSWORD),
        "is_active": True,
    }
    fields.update(values)
    user = _VrUser(**fields)
    session.add(user)
    await session.commit()
    return user


def _token(mail: FakeEmailUtils) -> str:
    """Read the token of the last message.

    Args:
        mail (FakeEmailUtils): The mailer.

    Returns:
        str: The plaintext token.
    """
    found = re.search(r"token=([A-Za-z0-9_\-]+)", mail.outbox[-1].body)
    assert found is not None
    return found.group(1)


class TestUserMailer:
    async def test_the_rule_is_off_by_default(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        user = await _user(session, _service(mail))
        mailer = UserMailer.from_settings(mail, AuthSettings(_env_file=None))
        outcome = await mailer.send_to_user(user, subject="Oi", body="texto")
        assert outcome is UserMailOutcomeEnum.SENT
        assert len(mail.outbox) == 1

    async def test_an_unproven_address_is_skipped_and_not_logged(
        self,
        session: AsyncSession,
        mail: FakeEmailUtils,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        user = await _user(session, _service(mail))
        settings = AuthSettings(_env_file=None, AUTH_EMAIL_VERIFIED_ONLY=True)
        mailer = UserMailer.from_settings(mail, settings)
        with caplog.at_level(logging.INFO):
            outcome = await mailer.send_to_user(user, subject="Oi", body="texto")
        assert outcome is UserMailOutcomeEnum.EMAIL_UNVERIFIED
        assert mail.outbox == []
        assert str(user.id) in caplog.text
        assert _EMAIL not in caplog.text

    async def test_changing_the_address_blocks_again(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        user = await _user(session, _service(mail), email_verified_at=utcnow())
        mailer = UserMailer(mail, verified_only=True)
        assert verified_email(user) == _EMAIL
        assert mailer.may_send_to(user)
        user.email = "outra@example.com"
        await session.commit()
        await session.refresh(user)
        assert verified_email(user) is None
        assert not mailer.may_send_to(user)


class TestExemptMail:
    """The messages that confirm or recover the account always go out."""

    async def test_activation(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_EMAIL_VERIFIED_ONLY=True)
        await service.signup(session, email=_EMAIL, password=_PASSWORD)
        assert len(mail.outbox) == 1

    async def test_verification(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_EMAIL_VERIFIED_ONLY=True)
        user = await _user(session, service)
        await service.request_email_verification(session, user=user)
        assert len(mail.outbox) == 1

    async def test_password_reset(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_EMAIL_VERIFIED_ONLY=True)
        await _user(session, service)
        await service.request_password_reset(session, email=_EMAIL)
        assert len(mail.outbox) == 1

    async def test_email_change_and_the_notice_to_the_old_address(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_EMAIL_VERIFIED_ONLY=True)
        user = await _user(session, service)
        await service.request_email_change(
            session,
            user=user,
            new_email="nova@example.com",
            current_password=_PASSWORD,
        )
        token = _token(mail)
        await service.confirm_email_change(session, token=token)
        assert len(mail.outbox) == 2


class TestPasswordResetIsProof:
    async def test_a_mailed_link_stamps_the_column(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        user = await _user(session, service)
        await service.request_password_reset(session, email=_EMAIL)
        await service.confirm_password_reset(
            session, token=_token(mail), new_password="An0ther-pass-9!"
        )
        assert user.email_verified_at is not None

    async def test_a_link_from_the_response_does_not(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_RETURN_TOKEN_IN_RESPONSE=True)
        user = await _user(session, service)
        issued = await service.request_password_reset(session, email=_EMAIL)
        assert issued is not None
        await service.confirm_password_reset(
            session, token=issued.token, new_password="An0ther-pass-9!"
        )
        assert user.email_verified_at is None

    async def test_a_link_to_a_previous_address_does_not(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        user = await _user(session, service)
        await service.request_password_reset(session, email=_EMAIL)
        user.email = "nova@example.com"
        await session.commit()
        await service.confirm_password_reset(
            session, token=_token(mail), new_password="An0ther-pass-9!"
        )
        assert user.email_verified_at is None


class TestLoginRule:
    async def test_login_is_allowed_by_default(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        user = await _user(session, service)
        found = await service.login(session, email=_EMAIL, password=_PASSWORD)
        assert found.id == user.id

    async def test_only_the_right_password_learns_the_reason(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True)
        await _user(session, service)
        with pytest.raises(EmailNotVerifiedException) as caught:
            await service.login(session, email=_EMAIL, password=_PASSWORD)
        assert caught.value.status_code == 403
        assert caught.value.code == "EMAIL_NOT_VERIFIED"
        with pytest.raises(UnauthorizedException):
            await service.login(session, email=_EMAIL, password="wrong")

    async def test_refresh_is_refused(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True)
        user = await _user(session, service)
        _, refresh = service.issue_jwt_pair(user)
        with pytest.raises(EmailNotVerifiedException):
            await service.refresh_tokens(session, refresh_token=refresh)

    async def test_linked_social_login_is_refused(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(
            mail, AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True, AUTH_OAUTH_ENABLED=True
        )
        user = await _user(session, service)
        session.add(
            _VrAccount(
                user_id=user.id, provider="google", subject="sub-1", email=_EMAIL
            )
        )
        await session.commit()
        profile = OAuthUser(
            provider="google", subject="sub-1", email=_EMAIL, email_verified=True
        )
        with pytest.raises(EmailNotVerifiedException):
            await service.authenticate_oauth(session, profile, locale="pt-BR")

    @pytest.mark.parametrize(
        "flag", ["AUTH_AUTO_ACTIVATE", "AUTH_RETURN_TOKEN_IN_RESPONSE"]
    )
    def test_a_rule_nobody_could_satisfy_is_refused(self, flag: str) -> None:
        with pytest.raises(ValidationError, match=flag):
            AuthSettings(
                _env_file=None,
                AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True,
                **{flag: True},
            )

    async def test_the_way_out_over_http(
        self, factory: async_sessionmaker[AsyncSession], mail: FakeEmailUtils
    ) -> None:
        """403 at login, public resend, confirm, then login works."""
        service = _service(mail, AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True)
        async with factory() as opened:
            await _user(opened, service)

        async def get_session() -> AsyncIterator[AsyncSession]:
            async with factory() as opened:
                yield opened

        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(make_auth_router(service, session_factory=get_session))
        credentials = {"email": _EMAIL, "password": _PASSWORD}
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            refused = await client.post("/auth/login", json=credentials)
            assert refused.status_code == 403
            assert refused.json()["code"] == "EMAIL_NOT_VERIFIED"
            known = await client.post(
                "/auth/activation/request", json={"email": _EMAIL}
            )
            unknown = await client.post(
                "/auth/activation/request", json={"email": "x@example.com"}
            )
            assert known.status_code == unknown.status_code == 202
            assert known.json() == unknown.json()
            assert len(mail.outbox) == 1
            confirmed = await client.post(
                "/auth/email-verify/confirm", json={"token": _token(mail)}
            )
            assert confirmed.status_code == 200
            assert (
                await client.post("/auth/login", json=credentials)
            ).status_code == 200


class TestBackfill:
    async def test_lists_only_who_still_needs_a_link(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        pending = await _user(session, service, email="a@example.com")
        await _user(session, service, email="b@example.com", is_active=False)
        await _user(session, service, email="c@example.com", email_verified_at=utcnow())
        assert [
            user.id for user in await service.list_unverified_users(session, limit=10)
        ] == [pending.id]
        assert await service.send_email_verification(session, user=pending)
        await session.commit()
        assert await service.list_unverified_users(session, limit=10) == []

    async def test_an_expired_link_comes_back_to_the_list(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        user = await _user(session, service)
        session.add(
            _VrToken(
                user_id=user.id,
                purpose="email_verification",
                token_hash="h" * 64,
                expires_at=utcnow() - timedelta(hours=1),
            )
        )
        await session.commit()
        assert len(await service.list_unverified_users(session, limit=10)) == 1

    async def test_skips_verified_and_inactive(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail)
        done = await _user(session, service, email_verified_at=utcnow())
        off = await _user(session, service, email="b@example.com", is_active=False)
        assert not await service.send_email_verification(session, user=done)
        assert not await service.send_email_verification(session, user=off)
        assert mail.outbox == []

    async def test_refuses_a_link_that_would_prove_nothing(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_AUTO_ACTIVATE=True)
        user = await _user(session, service)
        with pytest.raises(RuntimeError, match="proves nothing"):
            await service.send_email_verification(session, user=user)


class TestTrust:
    async def test_is_refused_unless_allowed(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        with pytest.raises(PermissionError):
            await _service(mail).trust_unverified_emails(
                session, created_before=utcnow()
            )

    async def test_marks_only_accounts_older_than_the_cutoff(
        self, session: AsyncSession, mail: FakeEmailUtils
    ) -> None:
        service = _service(mail, AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=True)
        cutoff = utcnow() - timedelta(days=1)
        old = await _user(
            session,
            service,
            email="a@example.com",
            created_at=cutoff - timedelta(days=9),
        )
        new = await _user(session, service, email="b@example.com")
        marked = await service.trust_unverified_emails(session, created_before=cutoff)
        await session.commit()
        await session.refresh(old)
        await session.refresh(new)
        assert marked == 1
        assert old.email_verified_at is not None
        assert new.email_verified_at is None
