"""What a delete would take along, detach, or be refused by.

A confirmation screen has to say "deletes 3 lots and 120 items, detaches 4
notes" or "cannot be deleted: 7 shipments". Counting that by hand means listing
every child table, and the one added next month is missed in silence.
:func:`deletion_impact` reads the foreign keys and the mappers instead::

    impact = await deletion_impact(session, OrderModel, order_id)

    impact.deleted  # {"order_items": 120}
    impact.detached  # {"notes": 4}
    impact.blocking  # {"shipments": 7}
    impact.blocked  # True

Nothing is written. The rows are read as primary keys, in pieces, and the
delete is replayed over them in memory.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any, cast

from sqlalchemy import Table, inspect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapper

from tempest_fastapi_sdk.db._deletion_links import RowId, RowLinks
from tempest_fastapi_sdk.db._deletion_orm import (
    OrmPlan,
    entity_rows,
    find_entity,
    order_entities,
    plan_orm_delete,
)
from tempest_fastapi_sdk.db._deletion_replay import (
    DeletionReplay,
    order_matters,
    sort_keys,
)
from tempest_fastapi_sdk.db.search import POSTGRESQL_DIALECT
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException


@dataclass(frozen=True)
class DeletionImpact:
    """Rows a delete reaches, counted by table and by what happens to them.

    Each row is counted once, however many paths lead to it: a row that blocks
    is only in :attr:`blocking`, and a row that one path deletes and another
    detaches is only in :attr:`deleted`. The record itself is in none of them.
    Tables with no row are left out.

    When :attr:`blocked` is ``True`` nothing is deleted; :attr:`deleted` and
    :attr:`detached` then say what would happen once the blocking rows were
    out of the way.

    Attributes:
        deleted (dict[str, int]): Rows removed with the record, by table name
            (``schema.table`` when the table declares a schema).
        detached (dict[str, int]): Rows that stay and lose the reference.
        blocking (dict[str, int]): Rows that make the delete fail.
    """

    deleted: dict[str, int] = field(default_factory=dict)
    detached: dict[str, int] = field(default_factory=dict)
    blocking: dict[str, int] = field(default_factory=dict)

    @property
    def blocked(self) -> bool:
        """Whether the delete would be refused.

        Returns:
            bool: ``True`` when :attr:`blocking` has any row.
        """
        return bool(self.blocking)


def _count(rows: Collection[RowId], weights: dict[RowId, int]) -> dict[str, int]:
    """Count rows by table.

    Args:
        rows (Collection[RowId]): The rows.
        weights (dict[RowId, int]): Rows that stand for more than one.

    Returns:
        dict[str, int]: Table name to count, in alphabetical order.
    """
    totals: Counter[str] = Counter()
    for row in rows:
        totals[row[0]] += weights.get(row, 1)
    return dict(sorted(totals.items()))


async def deletion_impact(
    session: AsyncSession,
    model: type[DeclarativeBase],
    id: object,
    *,
    orm_cascade: bool = False,
) -> DeletionImpact:
    """Count what deleting one record deletes, detaches, or is refused by.

    The two ways of deleting a record do not reach the same rows, so say which
    one the service uses:

    * ``orm_cascade=False`` is :meth:`BaseRepository.delete
      <tempest_fastapi_sdk.db.BaseRepository.delete>`, ``delete_batch`` and
      ``delete_many``: a ``DELETE`` statement, where only the ``ON DELETE`` of
      each foreign key counts and ``relationship(cascade=...)`` is ignored.
    * ``orm_cascade=True`` is ``session.delete(instance)`` and
      ``BaseRepository.delete_audited``: the unit of work applies the
      relationships first, and the foreign keys act on what is left.

    Soft-deleted rows are counted: a physical delete reaches them too. The
    tenant of the record is not checked; that is the caller's job.

    The read runs with ``no_autoflush``: what the session has pending is
    neither written nor counted. Flush first when it matters. Every row the
    delete reaches costs one primary key in memory.

    Args:
        session (AsyncSession): The session to read with.
        model (type[DeclarativeBase]): The mapped class of the record.
        id (object): Its primary key; a tuple, in the order of the mapper's
            primary key, when it is composite.
        orm_cascade (bool): Whether the record is deleted through
            ``session.delete``.

    Returns:
        DeletionImpact: The counts.

    Raises:
        NotFoundException: No row of ``model`` has that primary key.
        ValueError: ``id`` does not have one value per primary-key column.
    """
    mapper = cast("Mapper[Any]", inspect(model))
    identity = id if isinstance(id, tuple) else (id,)
    if len(identity) != len(mapper.primary_key):
        raise ValueError(
            f"{model.__name__} has {len(mapper.primary_key)} primary-key "
            f"column(s), got {len(identity)} value(s)"
        )
    links = RowLinks(session, mapper)
    root = await find_entity(links, mapper, identity)
    if root is None:
        raise NotFoundException(details={"id": str(id)})
    own = (await entity_rows(links, [root]))[root]
    if orm_cascade:
        plan = await plan_orm_delete(links, root)
    else:
        table = cast("Table", mapper.local_table)
        plan = OrmPlan(entities=[root], rows={root: [own[table.fullname]]})
    await links.load(
        [*plan.associations, *(row for rows in plan.rows.values() for row in rows)],
        plan.cleared,
    )
    dialect = session.get_bind(mapper).dialect.name
    if order_matters(links):
        await sort_keys(links, dialect)
    entities = order_entities(plan, links) if orm_cascade else plan.entities
    replay = DeletionReplay(
        links=links, queued=dialect == POSTGRESQL_DIALECT, cleared=set(plan.cleared)
    )
    for row in plan.associations:
        replay.delete(row)
    for entity in entities:
        for row in plan.rows[entity]:
            replay.delete(row)
    replay.commit()
    blocking = replay.blocking | plan.refused
    deleted = replay.removed - blocking - set(own.values())
    detached = replay.detached | {row for row, _ in plan.cleared}
    return DeletionImpact(
        deleted=_count(deleted, links.weights),
        detached=_count(detached - replay.removed - blocking, links.weights),
        blocking=_count(blocking, links.weights),
    )


__all__: list[str] = [
    "DeletionImpact",
    "deletion_impact",
]
