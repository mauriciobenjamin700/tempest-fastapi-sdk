"""Tables and helpers of the invitation tests."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy import Table, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.invitations import (
    BaseInvitationModel,
    InvitationService,
    IssuedInvitation,
    make_invitation_model,
)
from tempest_fastapi_sdk.utils import utcnow


class Account(BaseUserModel):
    """User table of the tests."""

    __tablename__ = "invitation_test_users"


Invitation = make_invitation_model(
    user_table="invitation_test_users",
    tablename="invitation_test_invitations",
    class_name="InvitationTestModel",
)

TABLES: list[Table] = [
    table
    for table in (Account.__table__, Invitation.__table__)
    if isinstance(table, Table)
]


def service_for(
    session: AsyncSession, *, autocommit: bool = True
) -> InvitationService[BaseInvitationModel]:
    """Build the service on a session.

    Args:
        session (AsyncSession): The session.
        autocommit (bool): Forwarded to the repository.

    Returns:
        InvitationService[BaseInvitationModel]: The service.
    """
    return InvitationService(
        BaseRepository(session, model=Invitation, autocommit=autocommit),
        public_payload_keys=frozenset({"team"}),
    )


async def invite(
    db: AsyncDatabaseManager, email: str = "ana@example.com"
) -> IssuedInvitation[BaseInvitationModel]:
    """Create an invitation on a session of its own.

    Args:
        db (AsyncDatabaseManager): The database.
        email (str): Who is invited.

    Returns:
        IssuedInvitation[BaseInvitationModel]: The invitation and its token.
    """
    async with db.get_session_context() as session:
        return await service_for(session).create(
            email=email, payload={"team": "Finance", "roles": ["approver"]}
        )


async def expire(db: AsyncDatabaseManager, invitation_id: UUID) -> None:
    """Move the expiry of an invitation to the past.

    Args:
        db (AsyncDatabaseManager): The database.
        invitation_id (UUID): The invitation.
    """
    async with db.get_session_context() as session:
        await session.execute(
            update(Invitation)
            .where(Invitation.id == invitation_id)
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )


async def create_account(session: AsyncSession, invitation: BaseInvitationModel) -> str:
    """Provision an account for the invited address.

    Args:
        session (AsyncSession): The service's session.
        invitation (BaseInvitationModel): The claimed invitation.

    Returns:
        str: The address.
    """
    session.add(Account(email=invitation.email, hashed_password="x"))
    await session.flush()
    return invitation.email


async def read(db: AsyncDatabaseManager, invitation_id: UUID) -> BaseInvitationModel:
    """Read an invitation on a fresh session.

    Args:
        db (AsyncDatabaseManager): The database.
        invitation_id (UUID): The invitation.

    Returns:
        BaseInvitationModel: The row.
    """
    async with db.get_session_context() as session:
        return (
            await session.scalars(
                select(Invitation).where(Invitation.id == invitation_id)
            )
        ).one()


async def accounts(db: AsyncDatabaseManager) -> int:
    """Count the accounts.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        int: How many there are.
    """
    async with db.get_session_context() as session:
        return await session.scalar(select(func.count()).select_from(Account)) or 0
