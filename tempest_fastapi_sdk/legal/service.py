"""Record acceptances and tell what is still pending."""

from __future__ import annotations

from enum import Enum
from typing import Generic

from sqlalchemy import select
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.transaction import transaction
from tempest_fastapi_sdk.db.upsert import dialect_insert
from tempest_fastapi_sdk.db.user_id import UserId
from tempest_fastapi_sdk.exceptions.legal import LegalVersionOutdatedException
from tempest_fastapi_sdk.legal.documents import LegalDocuments
from tempest_fastapi_sdk.legal.models import (
    IP_ADDRESS_MAX_LENGTH,
    USER_AGENT_MAX_LENGTH,
    BaseLegalAcceptanceModel,
)
from tempest_fastapi_sdk.legal.schemas import (
    LegalAcceptanceSchema,
    LegalStatusItemSchema,
    LegalStatusSchema,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

LegalAcceptanceModelT = TypeVar(
    "LegalAcceptanceModelT",
    bound=BaseLegalAcceptanceModel,
    default=BaseLegalAcceptanceModel,
)
"""Concrete :class:`BaseLegalAcceptanceModel` a service writes."""


def _client_text(text: str | None, limit: int) -> str | None:
    """Fit a text the client controls in its column.

    PostgreSQL refuses a ``NUL`` and a text longer than the column, and
    neither may cost the acceptance.

    Args:
        text (str | None): The text.
        limit (int): The column's length.

    Returns:
        str | None: The text without ``NUL``, cut, or ``None`` when nothing
        is left.
    """
    return (text or "").replace("\x00", "")[:limit] or None


class LegalService(Generic[LegalAcceptanceModelT]):
    """Accept the version in force and report the pending ones.

    Attributes:
        documents (LegalDocuments): The texts.
        acceptances (BaseRepository[LegalAcceptanceModelT]): Data access
            for the acceptances.
    """

    def __init__(
        self,
        documents: LegalDocuments,
        acceptances: BaseRepository[LegalAcceptanceModelT],
    ) -> None:
        """Initialize the service.

        Args:
            documents (LegalDocuments): The texts, one instance per process.
            acceptances (BaseRepository[LegalAcceptanceModelT]): Repository
                of the project's table.
        """
        self.documents: LegalDocuments = documents
        self.acceptances: BaseRepository[LegalAcceptanceModelT] = acceptances

    async def accept(
        self,
        user_id: UserId,
        kind: str | Enum,
        *,
        version: int | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> LegalAcceptanceSchema:
        """Record that a user accepted the version in force.

        Accepting again returns the first acceptance untouched. Two at the
        same time end in one row, by the table's uniqueness.

        Args:
            user_id (UserId): Who accepted.
            kind (str | Enum): Document type.
            version (int | None): The version the user read. ``None`` trusts
                that it was the current one.
            ip_address (str | None): Client address.
            user_agent (str | None): Client ``User-Agent``; cut to
                :data:`USER_AGENT_MAX_LENGTH` characters.

        Returns:
            LegalAcceptanceSchema: The acceptance on record.

        Raises:
            LegalDocumentNotFoundException: When there is no such type.
            LegalVersionOutdatedException: When ``version`` is not the one
                in force.
        """
        document = await self.documents.current(kind)
        if version is not None and version != document.version:
            raise LegalVersionOutdatedException(
                details={"kind": document.kind, "version": document.version}
            )
        model = self.acceptances.model
        session = self.acceptances.session
        async with transaction(session):
            await session.execute(
                dialect_insert(session, model)
                .values(
                    user_id=user_id,
                    kind=document.kind,
                    version=document.version,
                    content_sha256=document.content_sha256,
                    accepted_at=utcnow(),
                    ip_address=_client_text(ip_address, IP_ADDRESS_MAX_LENGTH),
                    user_agent=_client_text(user_agent, USER_AGENT_MAX_LENGTH),
                )
                .on_conflict_do_nothing(index_elements=["user_id", "kind", "version"])
            )
            row = (
                await session.execute(
                    select(
                        model.kind,
                        model.version,
                        model.content_sha256,
                        model.accepted_at,
                    ).where(
                        model.user_id == user_id,
                        model.kind == document.kind,
                        model.version == document.version,
                    )
                )
            ).one()
        return LegalAcceptanceSchema.model_validate(row)

    async def status(self, user_id: UserId) -> LegalStatusSchema:
        """Tell which documents the user still has to accept.

        A new version makes its type pending again, with nothing to run.

        Args:
            user_id (UserId): The user.

        Returns:
            LegalStatusSchema: One item per type, in the declared order.
        """
        model = self.acceptances.model
        rows = await self.acceptances.session.execute(
            select(model.kind, model.version, model.accepted_at)
            .where(model.user_id == user_id, model.kind.in_(self.documents.kinds))
            .order_by(model.version)
        )
        latest = {kind: (version, at) for kind, version, at in rows.tuples()}
        items: list[LegalStatusItemSchema] = []
        for kind in self.documents.kinds:
            current = (await self.documents.current(kind)).version
            accepted, accepted_at = latest.get(kind, (None, None))
            items.append(
                LegalStatusItemSchema(
                    kind=kind,
                    current_version=current,
                    accepted_version=accepted,
                    accepted_at=accepted_at,
                    pending=accepted is None or accepted < current,
                )
            )
        return LegalStatusSchema(
            items=items, pending=any(item.pending for item in items)
        )


__all__: list[str] = ["LegalService"]
