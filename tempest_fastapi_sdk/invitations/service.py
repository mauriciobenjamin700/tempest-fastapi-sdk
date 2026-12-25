"""Create, preview, accept, cancel and reissue invitations.

The database decides who accepts. :meth:`InvitationService.accept` claims the
row with one conditional ``UPDATE`` and runs the service's ``provision`` in the
same unit of work: a second accept waits for the first, and a ``provision``
that raises takes the claim back with it.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final, Generic, Protocol
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.transaction import savepoint, transaction
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.base import AppException
from tempest_fastapi_sdk.exceptions.invitations import (
    InvitationAlreadyAcceptedException,
    InvitationCancelledException,
    InvitationExpiredException,
    InvitationNotFoundException,
)
from tempest_fastapi_sdk.invitations.models import (
    BaseInvitationModel,
    InvitationStatusEnum,
)
from tempest_fastapi_sdk.invitations.schemas import InvitationPreviewSchema
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import (
    generate_opaque_token,
    hash_opaque_token,
)

DEFAULT_INVITATION_TTL: Final[timedelta] = timedelta(days=7)
"""How long an invitation can be accepted for, unless the service says."""

InvitationModelT = TypeVar(
    "InvitationModelT", bound=BaseInvitationModel, default=BaseInvitationModel
)
"""Concrete :class:`BaseInvitationModel` a service works on."""

InvitationModelT_contra = TypeVar(
    "InvitationModelT_contra", bound=BaseInvitationModel, contravariant=True
)
"""Invitation a provision hook reads."""

ProvisionedT = TypeVar("ProvisionedT")
"""What the provision hook returns, and :meth:`InvitationService.accept` too."""

ProvisionedT_co = TypeVar("ProvisionedT_co", covariant=True)
"""The same, on the side of the hook."""

_REFUSALS: Final[dict[InvitationStatusEnum, type[AppException]]] = {
    InvitationStatusEnum.ACCEPTED: InvitationAlreadyAcceptedException,
    InvitationStatusEnum.CANCELLED: InvitationCancelledException,
    InvitationStatusEnum.EXPIRED: InvitationExpiredException,
}
"""What each status that is not pending raises."""


class ProvisionInvitation(Protocol[InvitationModelT_contra, ProvisionedT_co]):
    """What accepting means in the project: an account, a membership, a plan."""

    def __call__(
        self, session: AsyncSession, invitation: InvitationModelT_contra, /
    ) -> Awaitable[ProvisionedT_co]:
        """Create what the invitation promised.

        Runs once the invitation is claimed and before anything is
        committed. Write through ``session`` only: work on another session
        is not undone when this fails. Do not commit, and do not send mail
        from here, because the transaction may still roll back.

        Args:
            session (AsyncSession): The service's session.
            invitation (InvitationModelT_contra): The claimed invitation,
                with its whole ``payload``.

        Returns:
            Awaitable[ProvisionedT_co]: Handed back by
            :meth:`InvitationService.accept`.
        """
        ...


@dataclass(frozen=True, slots=True)
class IssuedInvitation(Generic[InvitationModelT]):
    """An invitation and its link's token, which exists only here.

    ``repr`` leaves the token out, so logging this object does not log it.

    Attributes:
        invitation (InvitationModelT): The stored row.
        token (str): The plaintext token. Not recoverable afterwards.
    """

    invitation: InvitationModelT
    token: str = field(repr=False)


class InvitationService(Generic[InvitationModelT]):
    """Manage invitations addressed to an e-mail.

    Every write joins the caller's
    :func:`~tempest_fastapi_sdk.db.transaction.transaction` block. Without
    one, each call commits on its own, unless the repository was built with
    ``autocommit=False``, in which case the caller commits.

    Nothing is mailed: :meth:`create` and :meth:`reissue` return the token
    for the project to deliver after the commit. List and filter through the
    repository, on ``status`` like on any column.

    Attributes:
        repository (BaseRepository[InvitationModelT]): Invitation data access.
        ttl (timedelta): Lifetime of a new link.
    """

    def __init__(
        self,
        repository: BaseRepository[InvitationModelT],
        *,
        ttl: timedelta = DEFAULT_INVITATION_TTL,
        public_payload_keys: frozenset[str] = frozenset(),
    ) -> None:
        """Initialize the service.

        Args:
            repository (BaseRepository[InvitationModelT]): Repository of the
                concrete invitation.
            ttl (timedelta): Lifetime of a new link.
            public_payload_keys (frozenset[str]): Payload keys
                :meth:`preview` shows. None by default.

        Raises:
            ValueError: When ``ttl`` is not positive.
        """
        self.repository: BaseRepository[InvitationModelT] = repository
        self.ttl: timedelta = _positive(ttl)
        self._public_payload_keys: frozenset[str] = public_payload_keys

    @property
    def _session(self) -> AsyncSession:
        """Return the repository's session.

        Returns:
            AsyncSession: The session.
        """
        return self.repository.session

    @asynccontextmanager
    async def _unit_of_work(self) -> AsyncGenerator[None, None]:
        """Undo everything inside when it raises, whoever owns the commit.

        The savepoint is what keeps the promise inside a caller's block: a
        caller that catches the exception and goes on would otherwise commit
        a claim whose provision failed.

        Yields:
            None: Control, inside the savepoint.
        """
        if self.repository.autocommit:
            async with transaction(self._session), savepoint(self._session):
                yield
            return
        async with savepoint(self._session):
            yield

    async def create(
        self,
        *,
        email: str,
        invited_by: UserId | None = None,
        payload: Mapping[str, JsonValue] | None = None,
        ttl: timedelta | None = None,
    ) -> IssuedInvitation[InvitationModelT]:
        """Store an invitation and return its token, once.

        The same address may hold several pending invitations, one per group
        for instance.

        Args:
            email (str): Who is invited. Not validated here: type it as
                ``EmailStr`` in the request schema.
            invited_by (UserId | None): Who invites; ``None`` for the system.
            payload (Mapping[str, JsonValue] | None): What ``provision``
                will need, such as roles. Check that the inviter may grant
                them before calling.
            ttl (timedelta | None): Lifetime of this link. ``None`` uses the
                service's.

        Returns:
            IssuedInvitation[InvitationModelT]: The row and the plaintext
            token.

        Raises:
            ValueError: When ``ttl`` is not positive.
        """
        token, token_hash = generate_opaque_token()
        invitation = self.repository.model(
            email=email,
            invited_by=invited_by,
            payload=dict(payload or {}),
            token_hash=token_hash,
            expires_at=self._expiry(ttl),
        )
        async with self._unit_of_work():
            self._session.add(invitation)
            await self._session.flush()
        return IssuedInvitation(invitation=invitation, token=token)

    async def preview(self, token: str) -> InvitationPreviewSchema:
        """Show the public side of a pending invitation, changing nothing.

        Args:
            token (str): The plaintext token.

        Returns:
            InvitationPreviewSchema: Address, expiry and the public payload.

        Raises:
            InvitationNotFoundException: When the token is not recognized.
            InvitationAlreadyAcceptedException: When it was accepted.
            InvitationCancelledException: When it was cancelled.
            InvitationExpiredException: When it expired.
        """
        invitation = await self._find(
            self.repository.model.token_hash == hash_opaque_token(token)
        )
        refusal = _REFUSALS.get(invitation.status)
        if refusal is not None:
            raise refusal()
        return InvitationPreviewSchema(
            email=invitation.email,
            expires_at=invitation.expires_at,
            payload={
                key: value
                for key, value in invitation.payload.items()
                if key in self._public_payload_keys
            },
        )

    async def accept(
        self,
        token: str,
        *,
        provision: ProvisionInvitation[InvitationModelT, ProvisionedT],
    ) -> ProvisionedT:
        """Claim the invitation and create what it promised, or neither.

        The row stays locked until the transaction ends. A simultaneous
        accept waits: it is refused if this one commits, and takes its turn
        if this one fails.

        Args:
            token (str): The plaintext token.
            provision (ProvisionInvitation[InvitationModelT, ProvisionedT]):
                Creates the account, the membership, whatever the project
                needs. An exception in it leaves the invitation pending and
                reaches the caller unchanged.

        Returns:
            ProvisionedT: What ``provision`` returned.

        Raises:
            InvitationNotFoundException: When the token is not recognized.
            InvitationAlreadyAcceptedException: When it was accepted.
            InvitationCancelledException: When it was cancelled.
            InvitationExpiredException: When it expired.
        """
        model = self.repository.model
        now = utcnow()
        async with self._unit_of_work():
            invitation = await self._claim(
                model.token_hash == hash_opaque_token(token),
                model.expires_at > now,
                now=now,
                accepted_at=now,
            )
            return await provision(self._session, invitation)

    async def cancel(self, invitation_id: UUID | int) -> InvitationModelT:
        """Stop a pending invitation from being accepted.

        Whether the caller may do it is the project's to check.

        Args:
            invitation_id (UUID | int): Primary key of the invitation.

        Returns:
            InvitationModelT: The cancelled row.

        Raises:
            InvitationNotFoundException: When there is no such invitation.
            InvitationAlreadyAcceptedException: When it was accepted.
            InvitationCancelledException: When it was cancelled before.
            InvitationExpiredException: When it expired.
        """
        model = self.repository.model
        now = utcnow()
        async with self._unit_of_work():
            return await self._claim(
                model.id == invitation_id,
                model.expires_at > now,
                now=now,
                cancelled_at=now,
            )

    async def reissue(
        self, invitation_id: UUID | int, *, ttl: timedelta | None = None
    ) -> IssuedInvitation[InvitationModelT]:
        """Replace the token and restart the lifetime.

        For an e-mail that never arrived, or an invitation that expired. The
        previous link stops working, and answers as not recognized.

        Args:
            invitation_id (UUID | int): Primary key of the invitation.
            ttl (timedelta | None): Lifetime of the new link. ``None`` uses
                the service's.

        Returns:
            IssuedInvitation[InvitationModelT]: The same row and its new
            plaintext token.

        Raises:
            InvitationNotFoundException: When there is no such invitation.
            InvitationAlreadyAcceptedException: When it was accepted.
            InvitationCancelledException: When it was cancelled.
            ValueError: When ``ttl`` is not positive.
        """
        token, token_hash = generate_opaque_token()
        expires_at = self._expiry(ttl)
        async with self._unit_of_work():
            invitation = await self._claim(
                self.repository.model.id == invitation_id,
                now=utcnow(),
                token_hash=token_hash,
                expires_at=expires_at,
            )
        return IssuedInvitation(invitation=invitation, token=token)

    def _expiry(self, ttl: timedelta | None) -> datetime:
        """Compute when a link issued now stops working.

        Args:
            ttl (timedelta | None): Lifetime; ``None`` uses the service's.

        Returns:
            datetime: The instant.

        Raises:
            ValueError: When ``ttl`` is not positive.
        """
        return utcnow() + (self.ttl if ttl is None else _positive(ttl))

    async def _claim(
        self,
        lookup: ColumnElement[bool],
        *conditions: ColumnElement[bool],
        now: datetime,
        **values: datetime | str,
    ) -> InvitationModelT:
        """Write ``values`` if the invitation is still open, in one statement.

        Two concurrent calls both issue the ``UPDATE`` and one of them finds
        the row still open. The read that follows a miss only names the
        reason.

        Args:
            lookup (ColumnElement[bool]): Which invitation.
            *conditions (ColumnElement[bool]): Required besides being neither
                accepted nor cancelled.
            now (datetime): Instant the reason is computed at.
            **values (datetime | str): Columns to write.

        Returns:
            InvitationModelT: The row as written.

        Raises:
            AppException: The refusal of the status it was found in.
        """
        model = self.repository.model
        invitation: InvitationModelT | None = await self._session.scalar(
            update(model)
            .where(
                lookup,
                model.accepted_at.is_(None),
                model.cancelled_at.is_(None),
                model.is_active.is_(True),
                *conditions,
            )
            .values(**values)
            .returning(model)
            .execution_options(synchronize_session=False, populate_existing=True)
        )
        if invitation is not None:
            return invitation
        found = await self._find(lookup)
        raise _REFUSALS.get(found.status_at(now), InvitationNotFoundException)()

    async def _find(self, lookup: ColumnElement[bool]) -> InvitationModelT:
        """Read one invitation as the database has it now.

        Args:
            lookup (ColumnElement[bool]): Which invitation.

        Returns:
            InvitationModelT: The row.

        Raises:
            InvitationNotFoundException: When there is none.
        """
        invitation: InvitationModelT | None = await self._session.scalar(
            select(self.repository.model)
            .where(lookup)
            .execution_options(populate_existing=True)
        )
        if invitation is None:
            raise InvitationNotFoundException()
        return invitation


def _positive(ttl: timedelta) -> timedelta:
    """Refuse a lifetime that would create an invitation already expired.

    Args:
        ttl (timedelta): The lifetime.

    Returns:
        timedelta: The same value.

    Raises:
        ValueError: When it is zero or negative.
    """
    if ttl <= timedelta(0):
        raise ValueError("ttl must be positive")
    return ttl


__all__: list[str] = [
    "DEFAULT_INVITATION_TTL",
    "InvitationService",
    "IssuedInvitation",
    "ProvisionInvitation",
]
