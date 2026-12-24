"""Which refused write counts as "the row is still referenced" (#1248).

A delete ends in a flush and a ``COMMIT`` that also carry what the session had
pending, and :meth:`BaseRepository.delete_audited` deletes through the ORM,
which writes to the children first. These pin the two readings that went wrong:
the ORM's ``UPDATE child SET parent_id = NULL`` refused by ``NOT NULL`` is a
delete conflict, and a pending insert refused at ``COMMIT`` is not.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import ForeignKey, String, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel, BaseRepository
from tempest_fastapi_sdk.db import BaseAuditLogModel
from tempest_fastapi_sdk.exceptions import ConflictException


class _CrateModel(BaseModel):
    """Parent with one ORM collection per kind of child key."""

    __tablename__ = "delete_cause_crate"

    name: Mapped[str] = mapped_column(String(50), nullable=False)
    bottles: Mapped[list[_CrateBottleModel]] = relationship()
    notes: Mapped[list[_CrateNoteModel]] = relationship()
    tags: Mapped[list[_CrateTagModel]] = relationship(passive_deletes="all")


class _CrateBottleModel(BaseModel):
    """Child that cannot exist without its crate."""

    __tablename__ = "delete_cause_bottle"

    crate_id: Mapped[UUID] = mapped_column(
        ForeignKey("delete_cause_crate.id"), nullable=False
    )
    label: Mapped[str] = mapped_column(String(50), nullable=False, default="x")


class _CrateNoteModel(BaseModel):
    """Child that can lose its crate."""

    __tablename__ = "delete_cause_note"

    crate_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("delete_cause_crate.id"), nullable=True
    )


class _CrateSealModel(BaseModel):
    """Child whose key is only checked at ``COMMIT``."""

    __tablename__ = "delete_cause_seal"

    crate_id: Mapped[UUID] = mapped_column(
        ForeignKey("delete_cause_crate.id", deferrable=True, initially="DEFERRED"),
        nullable=False,
    )


class _CrateTagModel(BaseModel):
    """Child that can lose its crate, on a collection that never lets it."""

    __tablename__ = "delete_cause_tag"

    crate_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("delete_cause_crate.id"), nullable=True
    )


class _CrateAuditModel(BaseAuditLogModel):
    """Audit table ``delete_audited`` writes to."""

    __tablename__ = "delete_cause_audit"


class CrateInUseException(ConflictException):
    """The domain 409 a service wires in."""

    code: str = "CRATE_IN_USE"


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession]:
    """Yield a session over an in-memory SQLite that enforces foreign keys."""
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        async with manager.get_session_context() as open_session:
            yield open_session
    finally:
        await manager.disconnect()


def _crates(session: AsyncSession) -> BaseRepository[_CrateModel]:
    """Build the repository under test.

    Args:
        session (AsyncSession): The database session.

    Returns:
        BaseRepository[_CrateModel]: A repository with the domain conflict.
    """
    return BaseRepository(
        session,
        model=_CrateModel,
        audit_model=_CrateAuditModel,
        delete_conflict_exception=CrateInUseException,
    )


class TestDeleteThroughTheOrm:
    """``delete_audited`` on a parent whose ``relationship()`` is the default."""

    async def test_a_child_that_needs_the_parent_is_a_conflict(
        self, session: AsyncSession
    ) -> None:
        """The ORM nulls the child's key first, and ``NOT NULL`` refuses it."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        session.add(_CrateBottleModel(crate_id=crate.id))
        await session.commit()

        with pytest.raises(CrateInUseException) as excinfo:
            await repo.delete_audited(crate)

        assert isinstance(excinfo.value.__cause__, IntegrityError)
        assert await repo.count() == 1

    async def test_a_child_that_does_not_is_let_go(self, session: AsyncSession) -> None:
        """A nullable key is set to ``NULL``: the delete goes through."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        session.add(_CrateNoteModel(crate_id=crate.id))
        await session.commit()

        await repo.delete_audited(crate)

        assert await repo.count() == 0
        kept = await session.scalar(
            select(func.count()).where(_CrateNoteModel.crate_id.is_(None))
        )
        assert kept == 1

    async def test_passive_deletes_all_keeps_the_child_in_the_way(
        self, session: AsyncSession
    ) -> None:
        """The ORM leaves the key alone, so the foreign key is what refuses."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        session.add(_CrateTagModel(crate_id=crate.id))
        await session.commit()

        with pytest.raises(CrateInUseException):
            await repo.delete_audited(crate)

    async def test_another_not_null_of_the_child_stays_raw(
        self, session: AsyncSession
    ) -> None:
        """A pending edit that nulls ``label`` says nothing about the crate."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        other = await repo.add(_CrateModel(name="b"))
        bottle = _CrateBottleModel(crate_id=other.id)
        session.add(bottle)
        await session.commit()
        await session.refresh(bottle)
        await session.refresh(crate)
        bottle.label = None  # type: ignore[assignment]

        with pytest.raises(IntegrityError, match="label"):
            await repo.delete_audited(crate)


class TestRefusedAtCommit:
    """A deferred key is refused by ``COMMIT``, which has no statement."""

    async def test_the_deleted_row_is_referenced(self, session: AsyncSession) -> None:
        """Nothing else was pending, so the delete is what was refused."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        session.add(_CrateSealModel(crate_id=crate.id))
        await session.commit()
        crate_id = crate.id

        with pytest.raises(CrateInUseException):
            await repo.delete(crate_id)

    @pytest.mark.parametrize("method", ["delete", "delete_many", "delete_batch"])
    async def test_a_pending_insert_with_a_broken_key_stays_raw(
        self, session: AsyncSession, method: str
    ) -> None:
        """SQLite words both alike, so a session with pending work is not guessed."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="free"))
        crate_id = crate.id
        session.add(_CrateSealModel(crate_id=uuid4()))

        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            if method == "delete":
                await repo.delete(crate_id)
            elif method == "delete_many":
                await repo.delete_many({"id": crate_id})
            else:
                await repo.delete_batch([crate_id])

    async def test_a_pending_insert_before_an_audited_delete(
        self, session: AsyncSession
    ) -> None:
        """The audit row ``delete_audited`` adds itself is not pending work."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="free"))
        session.add(_CrateSealModel(crate_id=uuid4()))

        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            await repo.delete_audited(crate)

    async def test_an_audited_delete_of_a_referenced_row(
        self, session: AsyncSession
    ) -> None:
        """Without anything pending, the deferred refusal is still a conflict."""
        repo = _crates(session)
        crate = await repo.add(_CrateModel(name="a"))
        session.add(_CrateSealModel(crate_id=crate.id))
        await session.commit()

        with pytest.raises(CrateInUseException):
            await repo.delete_audited(crate)
