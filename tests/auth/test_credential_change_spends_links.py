"""A recovery or identity change spends the links of the other flows.

``AUTH_SINGLE_ACTIVE_TOKEN`` supersedes a pending link only when a newer
link of the **same** purpose is issued. Before this, the transitions that
end a compromise left the links of the other flows alive:

* someone who learned the password once requests an e-mail change to an
  address they control; the owner notices and resets the password; the
  stale e-mail-change link still moves the account to the attacker's
  address, and a normal reset from there finishes the takeover;
* a reset link mailed to the previous, compromised mailbox still sets the
  password after the owner moved the account to a new address.

Every transition that changes how the account is recovered now spends the
pending ``PASSWORD_RESET`` and ``EMAIL_CHANGE`` links (and, for an address
change, the ``EMAIL_VERIFICATION`` ones), unless
``AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS=False``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pyotp
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from tempest_fastapi_sdk import BaseModel
from tempest_fastapi_sdk.auth import UserAuthService
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    MFAMixin,
    make_user_recovery_code_model,
    make_user_token_model,
)
from tempest_fastapi_sdk.exceptions import InvalidTokenException
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings


class _LinkSpendUser(MFAMixin, BaseUserModel):
    __tablename__ = "link_spend_users"


_LinkSpendToken = make_user_token_model(
    user_table="link_spend_users",
    tablename="link_spend_user_tokens",
    class_name="_LinkSpendToken",
)
_LinkSpendRecoveryCode = make_user_recovery_code_model(
    user_table="link_spend_users",
    tablename="link_spend_recovery_codes",
    class_name="_LinkSpendRecoveryCode",
)

_PASSWORD: str = "Str0ng-pass-12!"
_NEW_PASSWORD: str = "An0ther-pass-12!"
_ATTACKER_PASSWORD: str = "Attacker-pass-12!"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    """Yield a session over a fresh in-memory database.

    Yields:
        AsyncSession: The session every call of a test shares.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()


def _service(**overrides: Any) -> UserAuthService:
    """Build a service that echoes links back instead of mailing them.

    Args:
        **overrides (Any): ``AuthSettings`` field overrides.

    Returns:
        UserAuthService: The configured service.
    """
    overrides.setdefault("AUTH_AUTO_ACTIVATE", True)
    overrides.setdefault("AUTH_RETURN_TOKEN_IN_RESPONSE", True)
    overrides.setdefault("AUTH_EMAIL_CHANGE_NOTIFY_OLD", False)
    overrides.setdefault("AUTH_MFA_ENABLED", True)
    auth = AuthSettings(_env_file=None, **overrides)
    return UserAuthService(
        user_model=_LinkSpendUser,
        token_model=_LinkSpendToken,  # type: ignore[arg-type]
        auth_settings=auth,
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
        email=None,
    )


async def _account(service: UserAuthService, session: AsyncSession) -> Any:
    """Create the victim's active account.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The active session.

    Returns:
        Any: The persisted user.
    """
    user, _ = await service.signup(
        session, email="owner@example.com", password=_PASSWORD
    )
    await session.commit()
    return user


async def _pending_email_change(
    service: UserAuthService, session: AsyncSession, user: Any
) -> str:
    """Have the attacker start an e-mail change with the known password.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The active session.
        user (Any): The victim's account.

    Returns:
        str: The plaintext token of the link sent to the attacker.
    """
    issued = await service.request_email_change(
        session,
        user=user,
        current_password=_PASSWORD,
        new_email="attacker@example.com",
    )
    await session.commit()
    assert issued is not None
    return issued.token


async def _pending_reset(service: UserAuthService, session: AsyncSession) -> str:
    """Request a password-reset link for the victim.

    Args:
        service (UserAuthService): The service under test.
        session (AsyncSession): The active session.

    Returns:
        str: The plaintext reset token.
    """
    issued = await service.request_password_reset(session, email="owner@example.com")
    await session.commit()
    assert issued is not None
    return issued.token


class TestPasswordRecoverySpendsEmailChange:
    """Variant A of the finding: the owner's reset kills the attacker's move."""

    async def test_confirm_password_reset(self, session: AsyncSession) -> None:
        service = _service()
        user = await _account(service, session)
        user_id = user.id
        stale = await _pending_email_change(service, session, user)

        reset = await _pending_reset(service, session)
        await service.confirm_password_reset(
            session, token=reset, new_password=_NEW_PASSWORD
        )
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_email_change(session, token=stale)
        await session.rollback()
        email = await session.scalar(
            select(_LinkSpendUser.email).where(_LinkSpendUser.id == user_id)
        )
        assert email == "owner@example.com"

    async def test_change_password(self, session: AsyncSession) -> None:
        service = _service()
        user = await _account(service, session)
        stale = await _pending_email_change(service, session, user)
        stale_reset = await _pending_reset(service, session)

        await service.change_password(
            session,
            user=user,
            current_password=_PASSWORD,
            new_password=_NEW_PASSWORD,
        )
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_email_change(session, token=stale)
        await session.rollback()
        with pytest.raises(InvalidTokenException):
            await service.confirm_password_reset(
                session, token=stale_reset, new_password=_ATTACKER_PASSWORD
            )

    async def test_admin_set_password(self, session: AsyncSession) -> None:
        service = _service()
        user = await _account(service, session)
        stale = await _pending_email_change(service, session, user)

        await service.admin_set_password(
            session, user_id=user.id, new_password=_NEW_PASSWORD
        )
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_email_change(session, token=stale)

    async def test_mfa_reset(self, session: AsyncSession) -> None:
        service = _service()
        user = await _account(service, session)
        secret, _, _ = await service.mfa_enroll(
            session, user=user, recovery_code_model=_LinkSpendRecoveryCode
        )
        await service.mfa_confirm(session, user=user, code=pyotp.TOTP(secret).now())
        await session.commit()
        stale = await _pending_email_change(service, session, user)

        await service.mfa_reset(
            session, user=user, recovery_code_model=_LinkSpendRecoveryCode
        )
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_email_change(session, token=stale)


class TestEmailChangeSpendsPasswordReset:
    """Variant B: a reset link in the old mailbox dies with the move."""

    async def test_stale_reset_link_no_longer_sets_the_password(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        user = await _account(service, session)
        stale_reset = await _pending_reset(service, session)

        issued = await service.request_email_change(
            session,
            user=user,
            current_password=_PASSWORD,
            new_email="owner-new@example.com",
        )
        await session.commit()
        assert issued is not None
        await service.confirm_email_change(session, token=issued.token)
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_password_reset(
                session, token=stale_reset, new_password=_ATTACKER_PASSWORD
            )
        await session.rollback()
        logged_in = await service.login(
            session, email="owner-new@example.com", password=_PASSWORD
        )
        assert logged_in.id == user.id

    async def test_pending_verification_link_is_spent(
        self, session: AsyncSession
    ) -> None:
        service = _service()
        user = await _account(service, session)
        verification = await service.request_email_verification(session, user=user)
        await session.commit()
        assert verification is not None

        issued = await service.request_email_change(
            session,
            user=user,
            current_password=_PASSWORD,
            new_email="owner-new@example.com",
        )
        await session.commit()
        assert issued is not None
        await service.confirm_email_change(session, token=issued.token)
        await session.commit()

        with pytest.raises(InvalidTokenException):
            await service.confirm_email_verification(session, token=verification.token)


class TestOptOut:
    """``AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS=False`` restores the old rule."""

    async def test_links_of_other_purposes_survive(self, session: AsyncSession) -> None:
        service = _service(AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS=False)
        user = await _account(service, session)
        stale = await _pending_email_change(service, session, user)

        reset = await _pending_reset(service, session)
        await service.confirm_password_reset(
            session, token=reset, new_password=_NEW_PASSWORD
        )
        await session.commit()

        moved = await service.confirm_email_change(session, token=stale)
        assert moved.email == "attacker@example.com"
