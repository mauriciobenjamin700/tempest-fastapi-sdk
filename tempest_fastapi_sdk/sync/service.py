"""Push, pull and delete records an offline-first client owns."""

from __future__ import annotations

from typing import Any, Generic, cast
from uuid import UUID

from sqlalchemy import select, update
from typing_extensions import TypeVar

from tempest_fastapi_sdk.db.mixins import SoftDeleteMixin
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.db.transaction import transaction
from tempest_fastapi_sdk.db.user_id import UserIdT
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.schemas.pagination import (
    SyncFilterSchema,
    SyncPaginationSchema,
)
from tempest_fastapi_sdk.sync.limits import refuse_unstorable

SyncRepositoryT = TypeVar("SyncRepositoryT", bound=BaseRepository[Any, Any, Any])
"""Concrete repository of the synced table."""

SyncModelT = TypeVar("SyncModelT", bound=BaseModel)
"""Synced table: a ``BaseModel`` with ``SoftDeleteMixin``."""

SyncUpsertT = TypeVar("SyncUpsertT", bound=BaseSchema)
"""What the client pushes."""

SyncResponseT = TypeVar("SyncResponseT", bound=BaseSchema)
"""What the client reads back."""

_MANAGED_FIELDS: frozenset[str] = frozenset(
    {"id", "is_active", "created_at", "updated_at", "deleted_at"}
)
"""Columns the service writes, so a payload never may."""


class OwnedSyncService(
    Generic[SyncRepositoryT, SyncModelT, SyncUpsertT, SyncResponseT, UserIdT]
):
    """The four operations of a synced resource, scoped to its owner.

    The client generates the ``id`` and pushes with an idempotent ``PUT``;
    deleting leaves a tombstone the next pull delivers. A subclass declares
    what is synced::

        class BatchService(
            OwnedSyncService[
                BatchRepository, BatchModel, BatchUpsertSchema, BatchResponseSchema
            ]
        ):
            response_schema = BatchResponseSchema
            writable_fields = ("name", "property_id")
            owner_column = "owner_id"

    A fifth generic argument, ``int``, serves users keyed by integers.

    A record of another account answers the same ``404`` as one that does
    not exist, so an ``id`` cannot be probed.

    Attributes:
        response_schema (type[SyncResponseT]): Schema every read returns.
            Declare ``deleted_at`` in it, or the client cannot tell a
            tombstone.
        writable_fields (tuple[str, ...]): Payload fields copied to the
            columns of the same name. Nothing else in the payload is
            written.
        owner_column (str): Column holding the owner's key.
        repository (SyncRepositoryT): Data access for the table.
    """

    response_schema: type[SyncResponseT]
    writable_fields: tuple[str, ...]
    owner_column: str = "user_id"

    def __init__(self, repository: SyncRepositoryT) -> None:
        """Initialize the service.

        Args:
            repository (SyncRepositoryT): The repository to delegate to.

        Raises:
            TypeError: When the model has no ``SoftDeleteMixin``, or no
                column for the owner or for a writable field.
            ValueError: When ``writable_fields`` names the owner or a column
                the service manages.
        """
        self.repository: SyncRepositoryT = repository
        model = repository.model
        columns = set(model.__mapper__.columns.keys())
        if not issubclass(model, SoftDeleteMixin):
            raise TypeError(f"{model.__name__} must mix in SoftDeleteMixin")
        writable = set(self.writable_fields)
        managed = writable & (_MANAGED_FIELDS | {self.owner_column})
        if managed:
            raise ValueError(f"writable_fields cannot include {sorted(managed)}")
        missing = (writable | {self.owner_column}) - columns
        if missing:
            raise TypeError(f"{model.__name__} has no column {sorted(missing)}")

    async def upsert(
        self, user_id: UserIdT, record_id: UUID, data: SyncUpsertT
    ) -> SyncResponseT:
        """Create the record or replace it, in one atomic statement.

        ``INSERT ... ON CONFLICT (id) DO UPDATE ... WHERE owner = :user_id``:
        sending the same push again does not duplicate, two pushes at once
        end in one row holding what the last one wrote, and a row of another
        account is never touched. A deleted record comes back.

        Every writable field is replaced. One the client did not send takes
        the schema's default.

        The statement does not go through the unit of work, so repository
        signals do not fire. Side effects belong in :meth:`_after_save`,
        which shares the transaction.

        Args:
            user_id (UserIdT): Who is pushing.
            record_id (UUID): The ``id`` the client generated.
            data (SyncUpsertT): The payload.

        Returns:
            SyncResponseT: The record as stored.

        Raises:
            AppException: The repository's ``not_found_exception`` when the
                ``id`` belongs to another account, checked before the
                payload; its conflict exception when another constraint of
                the table refuses the row.
            ValidationException: When a value does not fit its column: a text
                too long or with a ``NUL``, an integer out of range.
        """
        payload = data.model_dump()
        values = {name: payload[name] for name in self.writable_fields}
        async with transaction(self.repository.session):
            await self._lock(user_id, record_id)
            refuse_unstorable(self.repository.model, values)
            await self._validate(user_id, record_id, data)
            rows: list[SyncModelT] = await self.repository.bulk_upsert(
                [
                    {
                        **values,
                        "id": record_id,
                        self.owner_column: user_id,
                    }
                ],
                conflict_columns=["id"],
                set_=lambda excluded: {
                    **{name: excluded[name] for name in self.writable_fields},
                    "updated_at": excluded["updated_at"],
                    "is_active": True,
                    "deleted_at": None,
                },
                conflict_where=getattr(self.repository.model, self.owner_column)
                == user_id,
                returning="rows",
                commit=False,
            )
            if not rows:
                self.repository._raise_not_found()
            record = rows[0]
            await self._after_save(user_id, record, data)
            return self._map_to_response(record)

    async def get_changes(
        self, user_id: UserIdT, filters: SyncFilterSchema
    ) -> SyncPaginationSchema[SyncResponseT]:
        """Return the owner's records changed since the client's watermark.

        Args:
            user_id (UserIdT): Whose records.
            filters (SyncFilterSchema): Watermark, cursor and page size.

        Returns:
            SyncPaginationSchema[SyncResponseT]: The page, tombstones
            included unless the filter turns them off.
        """
        page = await self.repository.changes_since(
            filters.since,
            filters={self.owner_column: user_id},
            cursor=filters.cursor,
            limit=filters.limit,
            include_deleted=filters.include_deleted,
        )
        return SyncPaginationSchema[SyncResponseT](
            items=[self._map_to_response(record) for record in page["items"]],
            next_cursor=page["next_cursor"],
            has_more=page["has_more"],
            limit=page["limit"],
            server_time=page["server_time"],
        )

    async def get_owned(self, user_id: UserIdT, record_id: UUID) -> SyncResponseT:
        """Return one live record of the owner.

        Args:
            user_id (UserIdT): Whose record.
            record_id (UUID): The record.

        Returns:
            SyncResponseT: The record.

        Raises:
            AppException: The repository's ``not_found_exception`` when it
                does not exist, belongs to another account or was deleted.
        """
        record = await self._get_record(user_id, record_id)
        if cast("SoftDeleteMixin", record).is_deleted:
            self.repository._raise_not_found()
        return self._map_to_response(record)

    async def delete_owned(self, user_id: UserIdT, record_id: UUID) -> None:
        """Turn a record into a tombstone, for the next pull to deliver.

        Stamps ``deleted_at`` and turns ``is_active`` off. Deleting again
        succeeds and changes nothing, so a client may repeat it.

        Args:
            user_id (UserIdT): Whose record.
            record_id (UUID): The record.

        Raises:
            AppException: The repository's ``not_found_exception`` when it
                does not exist or belongs to another account.
        """
        async with transaction(self.repository.session):
            await self._lock(user_id, record_id)
            record = await self._get_record(user_id, record_id)
            tombstone = cast("SoftDeleteMixin", record)
            if tombstone.is_deleted:
                return
            tombstone.mark_deleted()
            record.is_active = False
            await self.repository.update(record)

    async def _validate(
        self, user_id: UserIdT, record_id: UUID, data: SyncUpsertT
    ) -> None:
        """Check what the schema cannot. Override it; does nothing here.

        Runs after the ownership check and before the write, with the stored
        row, if there is one, locked.

        Args:
            user_id (UserIdT): Who is pushing.
            record_id (UUID): The record.
            data (SyncUpsertT): The payload.
        """

    async def _after_save(
        self, user_id: UserIdT, record: SyncModelT, data: SyncUpsertT
    ) -> None:
        """Do what must happen along with the push. Override it.

        Runs in the transaction of the write: raising undoes the record too.

        Args:
            user_id (UserIdT): Who pushed.
            record (SyncModelT): The row as stored.
            data (SyncUpsertT): The payload.
        """

    async def _require_owned(
        self,
        user_id: UserIdT,
        model: type[BaseModel],
        record_id: UUID | None,
        *,
        field: str,
        owner_column: str | None = None,
    ) -> None:
        """Refuse a payload that points at a record the user does not have.

        The database's foreign key only proves the row exists, not whose it
        is. For :meth:`_validate`.

        Args:
            user_id (UserIdT): Who is pushing.
            model (type[BaseModel]): Table the payload points at.
            record_id (UUID | None): The reference. ``None`` is accepted.
            field (str): Payload field to blame in the response.
            owner_column (str | None): Owner column of ``model``. Defaults
                to this service's.

        Raises:
            NotFoundException: When the row does not exist, belongs to
                another account or was deleted.
        """
        if record_id is None:
            return
        owner = getattr(model, owner_column or self.owner_column)
        query = select(model.id).where(model.id == record_id, owner == user_id)
        if issubclass(model, SoftDeleteMixin):
            query = query.where(model.deleted_at.is_(None))
        if await self.repository.session.scalar(query) is None:
            raise NotFoundException(field=field)

    async def _lock(self, user_id: UserIdT, record_id: UUID) -> None:
        """Lock the stored row and refuse one of another account.

        An ``UPDATE`` that changes nothing, instead of a ``SELECT``: it holds
        the row on PostgreSQL, and on SQLite, which has no ``FOR UPDATE``, it
        takes the write lock first. A transaction that starts by reading
        there fails with ``database is locked`` when another one commits
        before it writes, which is what a device pushing several records at
        once would cause.

        Args:
            user_id (UserIdT): Who is pushing.
            record_id (UUID): The record.

        Raises:
            AppException: The repository's ``not_found_exception`` when the
                row belongs to another account.
        """
        model = self.repository.model
        owner = await self.repository.session.scalar(
            update(model)
            .where(model.id == record_id)
            .values(updated_at=model.updated_at)
            .returning(getattr(model, self.owner_column)),
            execution_options={"synchronize_session": False},
        )
        if owner is not None and owner != user_id:
            self.repository._raise_not_found()

    async def _get_record(self, user_id: UserIdT, record_id: UUID) -> SyncModelT:
        """Load a record of the owner, deleted or not.

        Args:
            user_id (UserIdT): Whose record.
            record_id (UUID): The record.

        Returns:
            SyncModelT: The row.

        Raises:
            AppException: The repository's ``not_found_exception``.
        """
        record: SyncModelT = await self.repository.get(
            {"id": record_id, self.owner_column: user_id}
        )
        return record

    def _map_to_response(self, record: SyncModelT) -> SyncResponseT:
        """Build the response of a record.

        Args:
            record (SyncModelT): The row.

        Returns:
            SyncResponseT: ``response_schema`` read from its attributes.
        """
        return self.response_schema.model_validate(record)


__all__: list[str] = ["OwnedSyncService"]
