"""``deletion_impact`` on the cases a service meets (#1282).

``test_deletion_impact_differential.py`` compares it with real deletes over
generated schemas; here each rule has a name and a small schema of its own.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import (
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    Table,
    event,
    func,
    insert,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseRepository,
    NotFoundException,
)
from tempest_fastapi_sdk.db import (
    BaseAuditLogModel,
    BaseModel,
    DeletionImpact,
    SoftDeleteMixin,
    deletion_impact,
)


class _Base(DeclarativeBase):
    """Tables of this module, away from the shared metadata."""

    metadata = MetaData()


class _OrderModel(_Base):
    """The record a screen asks to delete."""

    __tablename__ = "orders"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    items: Mapped[list[_ItemModel]] = relationship(passive_deletes=True)


class _ItemModel(SoftDeleteMixin, _Base):
    """Goes with the order."""

    __tablename__ = "order_items"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"))


class _NoteModel(_Base):
    """Stays and loses the order."""

    __tablename__ = "notes"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL")
    )
    item_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("order_items.id", ondelete="CASCADE")
    )


class _ShipmentModel(_Base):
    """Refuses the delete."""

    __tablename__ = "shipments"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id"))


ORDER_TAGS = Table(
    "order_tags",
    _Base.metadata,
    Column("order_id", ForeignKey("orders.id", ondelete="CASCADE")),
    Column("tag", Integer),
)
"""A table with neither a model nor a primary key."""


class _BoxModel(_Base):
    """A parent whose cascades live in the mapper."""

    __tablename__ = "boxes"

    id: Mapped[int] = mapped_column(primary_key=True)
    owned: Mapped[list[_OwnedModel]] = relationship(cascade="all, delete-orphan")
    lent: Mapped[list[_LentModel]] = relationship()
    sealed: Mapped[list[_SealedModel]] = relationship()
    kept: Mapped[list[_KeptModel]] = relationship(passive_deletes="all")
    seen: Mapped[list[_WatchedModel]] = relationship(viewonly=True)


class _OwnedModel(_Base):
    """Deleted by the unit of work; the key alone would refuse."""

    __tablename__ = "owned"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(ForeignKey("boxes.id"))


class _LentModel(_Base):
    """Detached by the unit of work, although the key says ``CASCADE``."""

    __tablename__ = "lent"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int | None] = mapped_column(
        ForeignKey("boxes.id", ondelete="CASCADE")
    )


class _SealedModel(_Base):
    """The unit of work tries to detach it and ``NOT NULL`` refuses."""

    __tablename__ = "sealed"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int] = mapped_column(ForeignKey("boxes.id", ondelete="CASCADE"))


class _KeptModel(_Base):
    """``passive_deletes="all"`` leaves it to the key."""

    __tablename__ = "kept"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int | None] = mapped_column(ForeignKey("boxes.id"))


class _WatchedModel(_Base):
    """Reached only by a ``viewonly`` relationship."""

    __tablename__ = "watched"

    id: Mapped[int] = mapped_column(primary_key=True)
    box_id: Mapped[int | None] = mapped_column(
        ForeignKey("boxes.id", ondelete="CASCADE")
    )


class _NodeModel(_Base):
    """A tree that may contain a cycle."""

    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE")
    )


class _SeatModel(_Base):
    """Composite primary key."""

    __tablename__ = "seats"

    row: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(primary_key=True)


class _TicketModel(_Base):
    """Composite foreign key."""

    __tablename__ = "tickets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["seat_row", "seat_number"],
            ["seats.row", "seats.number"],
            ondelete="CASCADE",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    seat_row: Mapped[int | None]
    seat_number: Mapped[int | None]


class _ShelfModel(BaseModel):
    """Parent used through a real repository."""

    __tablename__ = "impact_shelves"

    books: Mapped[list[_BookModel]] = relationship(cascade="all, delete-orphan")


class _BookModel(BaseModel):
    """Child whose key has no ``ON DELETE``."""

    __tablename__ = "impact_books"

    shelf_id: Mapped[UUID] = mapped_column(ForeignKey("impact_shelves.id"))


class _ImpactAuditModel(BaseAuditLogModel):
    """Audit table ``delete_audited`` writes to."""

    __tablename__ = "impact_audit"


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession]:
    """Yield a session over the schemas above, foreign keys enforced.

    Yields:
        AsyncSession: The session.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    async with db.get_session_context() as opened:
        connection = await opened.connection()
        await connection.run_sync(_Base.metadata.create_all)
        await connection.run_sync(
            BaseModel.metadata.create_all,
            tables=[
                _ShelfModel.__table__,
                _BookModel.__table__,
                _ImpactAuditModel.__table__,
            ],
        )
        await opened.commit()
        yield opened
    await db.disconnect()


async def _add(session: AsyncSession, *instances: Any) -> None:
    """Persist some instances one by one and forget them.

    Args:
        session (AsyncSession): The session.
        *instances (Any): Mapped instances, parents first.
    """
    for instance in instances:
        session.add(instance)
        await session.flush()
    await session.commit()
    session.expunge_all()


async def _order(session: AsyncSession) -> UUID:
    """Create an order with one row of each kind, plus another order.

    Args:
        session (AsyncSession): The session.

    Returns:
        UUID: The order.
    """
    order, other, item = uuid4(), uuid4(), uuid4()
    await _add(
        session,
        _OrderModel(id=order),
        _OrderModel(id=other),
        _ItemModel(id=item, order_id=order),
        _ItemModel(order_id=order),
        _ItemModel(order_id=other),
        _NoteModel(order_id=order),
        _NoteModel(order_id=order, item_id=item),
        _NoteModel(order_id=other),
    )
    await session.execute(
        insert(ORDER_TAGS),
        [{"order_id": order, "tag": 1}] * 2 + [{"order_id": other, "tag": 1}],
    )
    await session.commit()
    return order


class TestCounts:
    async def test_each_row_is_counted_once_by_its_final_fate(
        self, session: AsyncSession
    ) -> None:
        """The note reached by ``SET NULL`` and by ``CASCADE`` is deleted."""
        order = await _order(session)

        impact = await deletion_impact(session, _OrderModel, order)

        assert impact == DeletionImpact(
            deleted={"notes": 1, "order_items": 2, "order_tags": 2},
            detached={"notes": 1},
        )
        assert not impact.blocked
        await session.delete(await session.get_one(_OrderModel, order))
        await session.commit()
        assert await session.scalar(select(func.count(_NoteModel.id))) == 2
        assert await session.scalar(select(func.count(_ItemModel.id))) == 1

    async def test_blocking_rows_are_named_and_the_rest_is_still_told(
        self, session: AsyncSession
    ) -> None:
        order = await _order(session)
        await _add(session, _ShipmentModel(order_id=order))

        impact = await deletion_impact(session, _OrderModel, order)

        assert impact.blocked
        assert impact.blocking == {"shipments": 1}
        assert impact.deleted["order_items"] == 2

    async def test_a_record_nobody_references(self, session: AsyncSession) -> None:
        await _add(session, _NodeModel(id=1))

        assert await deletion_impact(session, _NodeModel, 1) == DeletionImpact()

    async def test_soft_deleted_rows_count(self, session: AsyncSession) -> None:
        """A physical delete reaches them, so the count includes them."""
        order = uuid4()
        item = _ItemModel(order_id=order)
        item.mark_deleted()
        await _add(session, _OrderModel(id=order), item)

        impact = await deletion_impact(session, _OrderModel, order)

        assert impact.deleted == {"order_items": 1}

    async def test_a_cycle_ends_and_leaves_the_record_out(
        self, session: AsyncSession
    ) -> None:
        await _add(
            session,
            _NodeModel(id=1),
            _NodeModel(id=2, parent_id=1),
            _NodeModel(id=3, parent_id=2),
        )
        (await session.get_one(_NodeModel, 1)).parent_id = 3
        await session.commit()

        impact = await deletion_impact(session, _NodeModel, 1)

        assert impact == DeletionImpact(deleted={"nodes": 2})

    async def test_composite_keys(self, session: AsyncSession) -> None:
        await _add(
            session,
            _SeatModel(row=1, number=1),
            _SeatModel(row=1, number=2),
            _TicketModel(id=1, seat_row=1, seat_number=1),
            _TicketModel(id=2, seat_row=1, seat_number=2),
            _TicketModel(id=3, seat_row=1, seat_number=None),
        )

        impact = await deletion_impact(session, _SeatModel, (1, 1))

        assert impact == DeletionImpact(deleted={"tickets": 1})


class TestWayOfDeleting:
    async def test_the_relationships_change_the_answer(
        self, session: AsyncSession
    ) -> None:
        """One schema, two answers, and each is what its delete does."""
        await _add(
            session,
            _BoxModel(id=1),
            _OwnedModel(id=1, box_id=1),
            _LentModel(id=1, box_id=1),
            _WatchedModel(id=1, box_id=1),
        )

        statement = await deletion_impact(session, _BoxModel, 1)
        unit_of_work = await deletion_impact(session, _BoxModel, 1, orm_cascade=True)

        assert statement == DeletionImpact(
            deleted={"lent": 1, "watched": 1}, blocking={"owned": 1}
        )
        assert unit_of_work == DeletionImpact(
            deleted={"owned": 1, "watched": 1}, detached={"lent": 1}
        )
        await session.delete(await session.get_one(_BoxModel, 1))
        await session.commit()
        assert await session.scalar(select(func.count(_OwnedModel.id))) == 0
        assert await session.scalar(select(func.count(_WatchedModel.id))) == 0
        assert await session.scalar(select(_LentModel.box_id)) is None
        assert await session.scalar(select(func.count(_LentModel.id))) == 1

    async def test_a_child_the_unit_of_work_cannot_detach(
        self, session: AsyncSession
    ) -> None:
        """``CASCADE`` on the key does not help without ``passive_deletes``."""
        await _add(session, _BoxModel(id=1), _SealedModel(id=1, box_id=1))

        impact = await deletion_impact(session, _BoxModel, 1, orm_cascade=True)

        assert impact == DeletionImpact(blocking={"sealed": 1})
        await session.delete(await session.get_one(_BoxModel, 1))
        with pytest.raises(IntegrityError, match="NOT NULL"):
            await session.flush()
        await session.rollback()

    async def test_passive_deletes_all_leaves_the_key_to_decide(
        self, session: AsyncSession
    ) -> None:
        await _add(session, _BoxModel(id=1), _KeptModel(id=1, box_id=1))

        impact = await deletion_impact(session, _BoxModel, 1, orm_cascade=True)

        assert impact == DeletionImpact(blocking={"kept": 1})
        await session.delete(await session.get_one(_BoxModel, 1))
        with pytest.raises(IntegrityError, match="FOREIGN KEY"):
            await session.flush()
        await session.rollback()

    async def test_the_default_is_what_the_repository_delete_does(
        self, session: AsyncSession
    ) -> None:
        """``delete`` is refused where ``delete_audited`` goes through."""
        shelf = uuid4()
        await _add(session, _ShelfModel(id=shelf), _BookModel(shelf_id=shelf))
        repository = BaseRepository(
            session, model=_ShelfModel, audit_model=_ImpactAuditModel
        )

        plain = await deletion_impact(session, _ShelfModel, shelf)
        audited = await deletion_impact(session, _ShelfModel, shelf, orm_cascade=True)

        assert plain == DeletionImpact(blocking={"impact_books": 1})
        assert audited == DeletionImpact(deleted={"impact_books": 1})
        with pytest.raises(IntegrityError):
            await repository.delete(shelf)
        await repository.delete_audited(await repository.get_by_id(shelf))
        assert await session.scalar(select(func.count(_BookModel.id))) == 0

    async def test_a_key_no_relationship_describes_is_reported(
        self, session: AsyncSession
    ) -> None:
        """SQLAlchemy orders deletes by relationship, not by foreign key."""

        class Base(DeclarativeBase):
            """Schema of this test."""

        class Root(Base):
            """Deletes both children."""

            __tablename__ = "root"
            id: Mapped[int] = mapped_column(primary_key=True)
            first: Mapped[list[AFirst]] = relationship(cascade="all")
            second: Mapped[list[BSecond]] = relationship(cascade="all")

        class AFirst(Base):
            """Referenced by ``BSecond``; its name sorts first."""

            __tablename__ = "first"
            id: Mapped[int] = mapped_column(primary_key=True)
            root_id: Mapped[int] = mapped_column(ForeignKey("root.id"))

        class BSecond(Base):
            """Points at ``AFirst`` without a relationship."""

            __tablename__ = "second"
            id: Mapped[int] = mapped_column(primary_key=True)
            root_id: Mapped[int] = mapped_column(ForeignKey("root.id"))
            first_id: Mapped[int] = mapped_column(ForeignKey("first.id"))

        await (await session.connection()).run_sync(Base.metadata.create_all)
        await _add(
            session,
            Root(id=1),
            AFirst(id=1, root_id=1),
            BSecond(id=1, root_id=1, first_id=1),
        )

        impact = await deletion_impact(session, Root, 1, orm_cascade=True)

        assert impact.blocking == {"second": 1}
        await session.delete(await session.get_one(Root, 1))
        with pytest.raises(IntegrityError):
            await session.flush()
        await session.rollback()


class TestReadOnly:
    async def test_pending_changes_are_neither_flushed_nor_counted(
        self, session: AsyncSession
    ) -> None:
        order = await _order(session)
        pending = _ItemModel(order_id=order)
        session.add(pending)

        impact = await deletion_impact(session, _OrderModel, order, orm_cascade=True)

        assert impact.deleted["order_items"] == 2
        assert pending in session.new
        assert list(session.identity_map) == []

    async def test_many_rows_in_few_statements(self, session: AsyncSession) -> None:
        """More keys than a driver accepts as parameters in one statement."""
        order = uuid4()
        await _add(session, _OrderModel(id=order))
        await session.execute(
            insert(_ItemModel), [{"order_id": order} for _ in range(40_000)]
        )
        await session.commit()
        statements: list[str] = []
        bind = session.get_bind()

        def _record(*args: Any) -> None:
            """Keep the text of each statement."""
            statements.append(args[2])

        event.listen(bind, "before_cursor_execute", _record)
        try:
            impact = await deletion_impact(session, _OrderModel, order)
        finally:
            event.remove(bind, "before_cursor_execute", _record)

        assert impact.deleted == {"order_items": 40_000}
        assert len(statements) <= 15
        assert {text.split()[0] for text in statements} <= {"BEGIN", "SELECT"}
        assert not session.identity_map


class TestRefusedArguments:
    async def test_a_missing_record_is_a_404(self, session: AsyncSession) -> None:
        missing = uuid4()

        with pytest.raises(NotFoundException) as raised:
            await deletion_impact(session, _OrderModel, missing)

        assert raised.value.details == {"id": str(missing)}

    async def test_a_key_with_the_wrong_number_of_values(
        self, session: AsyncSession
    ) -> None:
        with pytest.raises(ValueError, match="2 primary-key"):
            await deletion_impact(session, _SeatModel, 1)
