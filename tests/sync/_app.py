"""Tables, services and app shared by the sync tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header
from sqlalchemy import (
    JSON,
    BigInteger,
    ForeignKey,
    Integer,
    MetaData,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    BaseResponseSchema,
    BaseSchema,
    register_exception_handlers,
)
from tempest_fastapi_sdk.db import SoftDeleteMixin
from tempest_fastapi_sdk.exceptions import ConflictException
from tempest_fastapi_sdk.sync import OwnedSyncService, make_sync_router


class SyncTable(BaseModel):
    """Keeps these tables out of the metadata every test shares.

    A test of ``tempest db`` that runs in the same worker autogenerates a
    migration from the shared metadata, and the ``JSONB`` variant below
    renders there as a ``Text()`` nothing imports.
    """

    __abstract__ = True

    metadata = MetaData(naming_convention=BaseModel.metadata.naming_convention)


class FarmModel(SyncTable, SoftDeleteMixin):
    """What a batch may point at."""

    __tablename__ = "sync_farms"

    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)


class BatchModel(SyncTable, SoftDeleteMixin):
    """A synced record, with an owner column that is not ``user_id``."""

    __tablename__ = "sync_batches"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_sync_batch_name"),)

    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    farm_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("sync_farms.id"), nullable=True, default=None
    )
    name: Mapped[str] = mapped_column(String(40), nullable=False)
    notes: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    reviewed_by: Mapped[str] = mapped_column(String(40), nullable=False, default="-")
    weight: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    tags: Mapped[dict[str, Any] | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True, default=None
    )


class IntNoteModel(SyncTable, SoftDeleteMixin):
    """A synced record of a user keyed by an integer."""

    __tablename__ = "sync_int_notes"

    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    text: Mapped[str] = mapped_column(String(40), nullable=False)


class BatchUpsertSchema(BaseSchema):
    """The push of a batch. ``reviewed_by`` is not writable."""

    name: str
    notes: str = ""
    farm_id: UUID | None = None
    reviewed_by: str = "client"
    weight: int | None = None
    tags: dict[str, Any] | None = None


class BatchResponseSchema(BaseResponseSchema):
    """A batch as the client reads it."""

    name: str
    notes: str
    farm_id: UUID | None
    reviewed_by: str
    deleted_at: datetime | None


class BatchRepository(BaseRepository[BatchModel]):
    """Data access for the batches."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind the repository.

        Args:
            session (AsyncSession): The session.
        """
        super().__init__(session, model=BatchModel)


class BatchService(
    OwnedSyncService[
        BatchRepository, BatchModel, BatchUpsertSchema, BatchResponseSchema
    ]
):
    """The synced batches."""

    response_schema = BatchResponseSchema
    writable_fields = ("name", "notes", "farm_id", "weight", "tags")
    owner_column = "owner_id"

    async def _validate(
        self, user_id: UUID, record_id: UUID, data: BatchUpsertSchema
    ) -> None:
        """Check the farm and refuse one name.

        Args:
            user_id (UUID): Who is pushing.
            record_id (UUID): The record.
            data (BatchUpsertSchema): The payload.

        Raises:
            ConflictException: When the name is ``"refused"``.
        """
        if data.name == "refused":
            raise ConflictException(code="REFUSED")
        await self._require_owned(user_id, FarmModel, data.farm_id, field="farm_id")

    async def _after_save(
        self, user_id: UUID, record: BatchModel, data: BatchUpsertSchema
    ) -> None:
        """Fail on demand, after the row was written.

        Args:
            user_id (UUID): Who pushed.
            record (BatchModel): The row.
            data (BatchUpsertSchema): The payload.

        Raises:
            ConflictException: When the notes are ``"explode"``.
        """
        if data.notes == "explode":
            raise ConflictException(code="EXPLODED")


class IntNoteUpsertSchema(BaseSchema):
    """The push of a note."""

    text: str


class IntNoteResponseSchema(BaseResponseSchema):
    """A note as the client reads it."""

    text: str


class IntNoteService(
    OwnedSyncService[
        BaseRepository[IntNoteModel],
        IntNoteModel,
        IntNoteUpsertSchema,
        IntNoteResponseSchema,
        int,
    ]
):
    """The synced notes of integer-keyed users."""

    response_schema = IntNoteResponseSchema
    writable_fields = ("text",)


TABLES: list[Any] = [model.__table__ for model in (FarmModel, BatchModel, IntNoteModel)]
"""Every table above, parents first."""


def make_app(db: AsyncDatabaseManager) -> FastAPI:
    """Build an app with the batches mounted.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        FastAPI: The app. ``X-User`` names the caller.
    """

    async def session() -> AsyncIterator[AsyncSession]:
        async with db.get_session_context() as opened:
            yield opened

    async def current_user_id(x_user: UUID = Header()) -> UUID:
        return x_user

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_sync_router(
            service_factory=lambda s: BatchService(BatchRepository(s)),
            session_factory=session,
            current_user_id=current_user_id,
            upsert_schema=BatchUpsertSchema,
            response_schema=BatchResponseSchema,
            prefix="/api/batches",
        )
    )
    return app
