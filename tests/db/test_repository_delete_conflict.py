"""Tests for ``delete_conflict_exception`` on the repository (#1248).

A row still referenced by a ``RESTRICT`` foreign key cannot be deleted, and
the database says so with an ``IntegrityError``. These run the four delete
methods against a SQLite engine with foreign keys on and assert that a
configured class turns the refusal into a domain 409, that every other
integrity error keeps its category, and that omitting the kwarg changes
nothing.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import ForeignKey, String, Uuid, text
from sqlalchemy.exc import DBAPIError, IntegrityError, MissingGreenlet
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db import BaseAuditLogModel, TenantScopedRepository
from tempest_fastapi_sdk.db.signals import (
    RepositorySignalEnum,
    connect,
    disconnect,
)
from tempest_fastapi_sdk.exceptions import ConflictException, NotFoundException


class _CategoryModel(BaseModel):
    """Parent row the products reference."""

    __tablename__ = "delete_conflict_category"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    name: Mapped[str] = mapped_column(String(50), nullable=False)


class _ProductModel(BaseModel):
    """Child row that keeps its category from being deleted."""

    __tablename__ = "delete_conflict_product"

    category_id: Mapped[UUID] = mapped_column(
        ForeignKey("delete_conflict_category.id", ondelete="RESTRICT"),
        nullable=False,
    )


class _AuditModel(BaseAuditLogModel):
    """Audit table ``delete_audited`` writes to."""

    __tablename__ = "delete_conflict_audit"


class CategoryInUseException(ConflictException):
    """The domain 409 a service wires in."""

    code: str = "CATEGORY_IN_USE"


TENANT: UUID = uuid4()

DeleteCall = Callable[
    [BaseRepository[_CategoryModel], _CategoryModel], Awaitable[object]
]
"""One of the four delete methods, applied to a loaded category."""


async def _delete(repo: BaseRepository[_CategoryModel], row: _CategoryModel) -> object:
    return await repo.delete(row.id)


async def _delete_many(
    repo: BaseRepository[_CategoryModel], row: _CategoryModel
) -> object:
    return await repo.delete_many({"id": row.id})


async def _delete_batch(
    repo: BaseRepository[_CategoryModel], row: _CategoryModel
) -> object:
    return await repo.delete_batch([row.id])


async def _delete_audited(
    repo: BaseRepository[_CategoryModel], row: _CategoryModel
) -> object:
    return await repo.delete_audited(row, actor="admin")


DELETES: dict[str, DeleteCall] = {
    "delete": _delete,
    "delete_many": _delete_many,
    "delete_batch": _delete_batch,
    "delete_audited": _delete_audited,
}
"""Every delete method, by name."""


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession]:
    """Yield a session over an in-memory SQLite that enforces foreign keys."""
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        async with manager.get_session_context() as open_session:
            enforced = await open_session.scalar(text("PRAGMA foreign_keys"))
            assert enforced == 1
            yield open_session
    finally:
        await manager.disconnect()


def _repositories(
    session: AsyncSession,
    *,
    delete_conflict_exception: type[ConflictException] | None,
    delete_conflict_message: str | None = None,
) -> dict[str, BaseRepository[_CategoryModel]]:
    """Build the plain and the tenant repository with the same configuration.

    Args:
        session (AsyncSession): The database session.
        delete_conflict_exception (type[ConflictException] | None): The class
            under test, or ``None`` for the default.
        delete_conflict_message (str | None): The message under test.

    Returns:
        dict[str, BaseRepository[_CategoryModel]]: Repository kind to instance.
    """
    tenant = TenantScopedRepository(
        session,
        model=_CategoryModel,
        tenant_id=TENANT,
        delete_conflict_exception=delete_conflict_exception,
        delete_conflict_message=delete_conflict_message,
    )
    tenant._audit_model = _AuditModel
    return {
        "base": BaseRepository(
            session,
            model=_CategoryModel,
            audit_model=_AuditModel,
            delete_conflict_exception=delete_conflict_exception,
            delete_conflict_message=delete_conflict_message,
        ),
        "tenant": tenant,
    }


async def _category_in_use(session: AsyncSession) -> _CategoryModel:
    """Insert a category with one product and return it loaded.

    Args:
        session (AsyncSession): The database session.

    Returns:
        _CategoryModel: The referenced category.
    """
    category = _CategoryModel(name="music", tenant_id=TENANT)
    session.add(category)
    await session.flush()
    session.add(_ProductModel(category_id=category.id))
    await session.commit()
    await session.refresh(category)
    return category


@pytest.mark.parametrize("kind", ["base", "tenant"])
@pytest.mark.parametrize("method", sorted(DELETES))
class TestReferencedRow:
    """Deleting a row a ``RESTRICT`` foreign key still points at."""

    async def test_configured_class_is_raised(
        self, session: AsyncSession, kind: str, method: str
    ) -> None:
        """The domain 409 replaces the ``IntegrityError``, which stays as cause."""
        category = await _category_in_use(session)
        repo = _repositories(session, delete_conflict_exception=CategoryInUseException)[
            kind
        ]

        with pytest.raises(CategoryInUseException) as excinfo:
            await DELETES[method](repo, category)

        assert excinfo.value.code == "CATEGORY_IN_USE"
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail == "Conflict deleting _CategoryModel"
        assert isinstance(excinfo.value.__cause__, IntegrityError)

    async def test_the_transaction_is_rolled_back_first(
        self, session: AsyncSession, kind: str, method: str
    ) -> None:
        """The session is out of the failed transaction and usable at once.

        The rollback expires every instance the session holds, so the row is
        read again instead of through the instance loaded before the delete.
        """
        category = await _category_in_use(session)
        category_id = category.id
        repo = _repositories(session, delete_conflict_exception=CategoryInUseException)[
            kind
        ]

        with pytest.raises(CategoryInUseException):
            await DELETES[method](repo, category)

        assert not session.in_transaction()
        assert (await repo.get_by_id(category_id)).name == "music"
        assert await BaseRepository(session, model=_AuditModel).count() == 0

    async def test_without_configuration_the_integrity_error_is_raw(
        self, session: AsyncSession, kind: str, method: str
    ) -> None:
        """Omitting the kwarg keeps the ``IntegrityError`` the 1.x always raised."""
        category = await _category_in_use(session)
        repo = _repositories(session, delete_conflict_exception=None)[kind]

        with pytest.raises(IntegrityError):
            await DELETES[method](repo, category)

        assert not session.in_transaction()

    async def test_custom_message(
        self, session: AsyncSession, kind: str, method: str
    ) -> None:
        """``delete_conflict_message`` replaces the text derived from the model."""
        category = await _category_in_use(session)
        repo = _repositories(
            session,
            delete_conflict_exception=CategoryInUseException,
            delete_conflict_message="Categoria em uso",
        )[kind]

        with pytest.raises(CategoryInUseException) as excinfo:
            await DELETES[method](repo, category)

        assert excinfo.value.detail == "Categoria em uso"


class TestInstancesAfterTheConflict:
    """The rollback expires every instance the session holds, not only the row."""

    @staticmethod
    async def _refused(session: AsyncSession) -> _CategoryModel:
        """Run a refused delete and return the instance loaded before it.

        Args:
            session (AsyncSession): The database session.

        Returns:
            _CategoryModel: The category, expired by the rollback.
        """
        category = await _category_in_use(session)
        repo = BaseRepository(
            session,
            model=_CategoryModel,
            delete_conflict_exception=CategoryInUseException,
        )
        with pytest.raises(CategoryInUseException):
            await repo.delete(category.id)
        return category

    async def test_reading_an_attribute_raises(self, session: AsyncSession) -> None:
        """``category.name`` after the 409 is a lazy load outside a greenlet.

        The in-memory engine hands out its one open connection, so the
        ``MissingGreenlet`` comes from the cursor and arrives wrapped in a
        ``DBAPIError``; an engine that has to connect raises it bare.
        """
        category = await self._refused(session)

        with pytest.raises(
            (MissingGreenlet, DBAPIError), match="greenlet_spawn has not been called"
        ):
            assert category.name

    async def test_refresh_loads_it_again(self, session: AsyncSession) -> None:
        """The session is usable, so ``refresh`` brings the values back."""
        category = await self._refused(session)

        await session.refresh(category)

        assert category.name == "music"


class TestOnlyTheDeleteIsTranslated:
    """The configured class answers for the refused ``DELETE`` and nothing else."""

    async def test_blanket_conflict_does_not_cover_delete(
        self, session: AsyncSession
    ) -> None:
        """``conflict_exception`` alone leaves the delete's error raw."""
        category = await _category_in_use(session)
        repo = BaseRepository(
            session, model=_CategoryModel, conflict_exception=CategoryInUseException
        )

        with pytest.raises(IntegrityError):
            await repo.delete(category.id)

    async def test_check_violation_stays_raw(self, session: AsyncSession) -> None:
        """An integrity error that is not a foreign key keeps its category."""
        category = await _category_in_use(session)
        await session.execute(
            text(
                "CREATE TRIGGER refuse_delete BEFORE DELETE ON "
                "delete_conflict_category BEGIN "
                "INSERT INTO delete_conflict_category (id, tenant_id) "
                "VALUES ('x', 'y'); END"
            )
        )
        await session.commit()
        repo = BaseRepository(
            session,
            model=_CategoryModel,
            delete_conflict_exception=CategoryInUseException,
        )

        with pytest.raises(IntegrityError, match="NOT NULL"):
            await repo.delete(category.id)

    async def test_pending_insert_with_a_broken_key_stays_raw(
        self, session: AsyncSession
    ) -> None:
        """A bad insert the delete's autoflush runs is not "category in use"."""
        category = _CategoryModel(name="free", tenant_id=TENANT)
        session.add(category)
        await session.commit()
        await session.refresh(category)
        repo = BaseRepository(
            session,
            model=_CategoryModel,
            delete_conflict_exception=CategoryInUseException,
        )
        session.add(_ProductModel(category_id=uuid4()))

        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            await repo.delete(category.id)

    async def test_missing_row_is_still_a_404(self, session: AsyncSession) -> None:
        """The not-found path does not change."""
        repo = BaseRepository(
            session,
            model=_CategoryModel,
            delete_conflict_exception=CategoryInUseException,
        )

        with pytest.raises(NotFoundException):
            await repo.delete(uuid4())

    async def test_delete_with_a_signal_handler(self, session: AsyncSession) -> None:
        """The path that loads the row for ``PRE_DELETE`` translates too."""
        seen: list[str] = []

        def record(instance: _CategoryModel) -> None:
            seen.append(instance.name)

        connect(_CategoryModel, RepositorySignalEnum.PRE_DELETE, record)
        try:
            category = await _category_in_use(session)
            repo = BaseRepository(
                session,
                model=_CategoryModel,
                delete_conflict_exception=CategoryInUseException,
            )

            with pytest.raises(CategoryInUseException):
                await repo.delete(category.id)
        finally:
            disconnect(_CategoryModel, RepositorySignalEnum.PRE_DELETE, record)

        assert seen == ["music"]


class TestTenantDeleteJoinsTheTransaction:
    """The tenant deletes commit with the block, not in the middle of it."""

    @pytest.mark.parametrize("method", ["delete", "delete_batch"])
    async def test_aborted_block_keeps_the_row(
        self, session: AsyncSession, method: str
    ) -> None:
        """Until 1.9.0 the delete committed the block it ran inside."""
        repo = TenantScopedRepository(session, model=_CategoryModel, tenant_id=TENANT)
        category = await repo.add(_CategoryModel(name="music"))

        with pytest.raises(RuntimeError, match="abort"):
            async with repo.transaction():
                await DELETES[method](repo, category)
                raise RuntimeError("abort")

        assert await repo.count() == 1

    @pytest.mark.parametrize("kind", ["base", "tenant"])
    async def test_conflict_inside_a_block_aborts_it_whole(
        self, session: AsyncSession, kind: str
    ) -> None:
        """The block, not the repository, rolls back what it had written."""
        category = await _category_in_use(session)
        repo = _repositories(session, delete_conflict_exception=CategoryInUseException)[
            kind
        ]

        with pytest.raises(CategoryInUseException):
            async with repo.transaction():
                await repo.add(_CategoryModel(name="extra", tenant_id=TENANT))
                await repo.delete(category.id)

        assert await repo.count() == 1
