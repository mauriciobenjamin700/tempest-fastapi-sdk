"""What ``session.delete`` does by itself, before the database takes over.

The unit of work deletes the rows its relationships cascade to, sets the key of
the other children to ``NULL``, deletes many-to-many association rows and only
then deletes the record, one table at a time. :func:`plan_orm_delete` works
that out from the mappers, for
:func:`~tempest_fastapi_sdk.db.deletion_impact.deletion_impact`.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from typing import Any, cast

from sqlalchemy import Column, ColumnElement, Table, func, select
from sqlalchemy.orm import (
    Mapper,
    RelationshipDirection,
    RelationshipProperty,
    aliased,
)

from tempest_fastapi_sdk.db._deletion_links import (
    MAX_BIND_PARAMETERS,
    NO_ACTION,
    RESTRICT,
    ReferencingKey,
    RowId,
    RowLinks,
    chunked,
    match_identities,
)

Entity = tuple[Mapper[Any], tuple[object, ...]]
"""One record: its concrete mapper and its primary key."""

ColumnPairs = frozenset[tuple[ColumnElement[Any], ColumnElement[Any]]]
"""``(referenced column, foreign key column)`` pairs of one key."""


@dataclass
class OrmPlan:
    """The part of a delete that the unit of work carries out.

    Attributes:
        entities (list[Entity]): The records it deletes, the root first.
        rows (dict[Entity, list[RowId]]): Rows of each record, in the order
            its tables are deleted.
        associations (list[RowId]): Many-to-many rows it deletes.
        cleared (set[tuple[RowId, str]]): Columns it sets to ``NULL``.
        refused (set[RowId]): Rows it cannot detach, because the column is
            ``NOT NULL``, or cannot order.
    """

    entities: list[Entity] = field(default_factory=list)
    rows: dict[Entity, list[RowId]] = field(default_factory=dict)
    associations: list[RowId] = field(default_factory=list)
    cleared: set[tuple[RowId, str]] = field(default_factory=set)
    refused: set[RowId] = field(default_factory=set)


def _attributes(
    entity: Any, mapper: Mapper[Any], columns: Iterable[ColumnElement[Any]]
) -> list[Any]:
    """Return the mapped attributes of some columns.

    Args:
        entity (Any): The mapped class, or an alias of it.
        mapper (Mapper[Any]): Its mapper.
        columns (Iterable[ColumnElement[Any]]): Columns of the mapper.

    Returns:
        list[Any]: One attribute per column.
    """
    return [
        getattr(entity, mapper.get_property_by_column(column).key) for column in columns
    ]


def _selected_identity(entity: Any, mapper: Mapper[Any]) -> list[Any]:
    """Return what identifies a record and says which class it is.

    Args:
        entity (Any): The mapped class, or an alias of it.
        mapper (Mapper[Any]): Its mapper.

    Returns:
        list[Any]: The primary key and, on a polymorphic hierarchy, the
        discriminator.
    """
    columns = list(mapper.primary_key)
    if mapper.polymorphic_on is not None:
        columns.append(mapper.polymorphic_on)
    return _attributes(entity, mapper, columns)


def _entity(mapper: Mapper[Any], values: Sequence[Any]) -> Entity:
    """Build a record from the values :func:`_selected_identity` read.

    Args:
        mapper (Mapper[Any]): The mapper that was queried.
        values (Sequence[Any]): The values.

    Returns:
        Entity: The record, under the mapper its discriminator names.
    """
    width = len(mapper.primary_key)
    if mapper.polymorphic_on is not None:
        mapper = mapper.polymorphic_map.get(values[width], mapper)
    return mapper, tuple(values[:width])


async def find_entity(
    links: RowLinks, mapper: Mapper[Any], identity: tuple[object, ...]
) -> Entity | None:
    """Look a record up by primary key.

    Args:
        links (RowLinks): Runs the read.
        mapper (Mapper[Any]): The mapper of the model.
        identity (tuple[object, ...]): The primary key.

    Returns:
        Entity | None: The record, or ``None`` when no row has that key.
    """
    model = mapper.class_
    found = await links.fetch(
        select(*_selected_identity(model, mapper)).where(
            *(
                attribute == value
                for attribute, value in zip(
                    _attributes(model, mapper, mapper.primary_key),
                    identity,
                    strict=True,
                )
            )
        )
    )
    return _entity(mapper, found[0]) if found else None


async def entity_rows(
    links: RowLinks, entities: Iterable[Entity]
) -> dict[Entity, dict[str, RowId]]:
    """Find the row each record has in each of its tables.

    Args:
        links (RowLinks): Runs the read, which only joined-table inheritance
            needs: a record in one table is its own primary key.
        entities (Iterable[Entity]): The records.

    Returns:
        dict[Entity, dict[str, RowId]]: Table ``fullname`` to row, the table
        of the most derived class last.
    """
    found: dict[Entity, dict[str, RowId]] = {}
    by_mapper: dict[Mapper[Any], list[tuple[object, ...]]] = defaultdict(list)
    for mapper, identity in entities:
        by_mapper[mapper].append(identity)
    for mapper, identities in by_mapper.items():
        tables = _tables(mapper)
        single = tables[0]
        if len(tables) == 1 and tuple(single.primary_key.columns) == mapper.primary_key:
            for identity in identities:
                found[mapper, identity] = {single.fullname: (single.fullname, identity)}
            continue
        columns = [links.identity_columns(table) for table in tables]
        model = mapper.class_
        keys = _attributes(model, mapper, mapper.primary_key)
        statement = select(*keys, *(c for group in columns for c in group)).select_from(
            model
        )
        size = MAX_BIND_PARAMETERS // len(keys)
        for piece in chunked(identities, size=size):
            for values in await links.fetch(
                statement.where(match_identities(keys, piece))
            ):
                position = len(keys)
                rows: dict[str, RowId] = {}
                for table, group in zip(tables, columns, strict=True):
                    end = position + len(group)
                    rows[table.fullname] = (table.fullname, values[position:end])
                    position = end
                found[mapper, values[: len(keys)]] = rows
    return found


def _tables(mapper: Mapper[Any]) -> list[Table]:
    """List the tables of a mapper, from the base class to the derived one.

    Args:
        mapper (Mapper[Any]): The mapper.

    Returns:
        list[Table]: Each table once.
    """
    tables = [
        level.local_table
        for level in reversed(list(mapper.iterate_to_root()))
        if isinstance(level.local_table, Table) and level.local_table in mapper.tables
    ]
    return list(dict.fromkeys(tables))


def _tables_left_to_the_database(mapper: Mapper[Any]) -> set[str]:
    """List the tables the unit of work does not delete from.

    Args:
        mapper (Mapper[Any]): A mapper.

    Returns:
        set[str]: Tables of a joined subclass mapped with
        ``passive_deletes=True``, whose rows go by ``ON DELETE CASCADE``.
    """
    return {
        level.local_table.fullname
        for level in mapper.iterate_to_root()
        if level.inherits is not None
        and level.passive_deletes
        and isinstance(level.local_table, Table)
        and level.local_table is not level.inherits.local_table
    }


def _relationships(mapper: Mapper[Any]) -> list[RelationshipProperty[Any]]:
    """List the relationships that write to the database.

    Args:
        mapper (Mapper[Any]): The mapper.

    Returns:
        list[RelationshipProperty[Any]]: All but the ``viewonly`` ones.
    """
    return [
        relation for relation in mapper.relationships.values() if not relation.viewonly
    ]


def _deletes_related(relation: RelationshipProperty[Any]) -> bool:
    """Tell whether deleting a record deletes what a relationship holds.

    Args:
        relation (RelationshipProperty[Any]): The relationship.

    Returns:
        bool: ``True`` for a delete cascade that loads the related rows.
    """
    if relation.passive_deletes:
        return False
    cascade = relation.cascade
    if relation.direction is RelationshipDirection.MANYTOONE:
        return bool(cascade.delete or cascade.delete_orphan)
    return bool(cascade.delete)


async def _related(
    links: RowLinks,
    relation: RelationshipProperty[Any],
    owners: Sequence[Entity],
    extra: Sequence[ColumnElement[Any]] = (),
    extra_related: Sequence[ColumnElement[Any]] = (),
) -> list[tuple[Entity, Entity, tuple[object, ...]]]:
    """Read the records a relationship holds, by primary key.

    Args:
        links (RowLinks): Runs the read.
        relation (RelationshipProperty[Any]): The relationship.
        owners (Sequence[Entity]): Records of one mapper.
        extra (Sequence[ColumnElement[Any]]): Owner columns to read too.
        extra_related (Sequence[ColumnElement[Any]]): Related columns to
            read too.

    Returns:
        list[tuple[Entity, Entity, tuple[object, ...]]]: Owner, related record
        and the extra values.
    """
    mapper = owners[0][0]
    owner = aliased(mapper.class_)
    target = aliased(relation.mapper.class_)
    keys = _attributes(owner, mapper, mapper.primary_key)
    identity = _selected_identity(target, relation.mapper)
    statement = select(
        *keys,
        *identity,
        *_attributes(owner, mapper, extra),
        *_attributes(target, relation.mapper, extra_related),
    ).join(getattr(owner, relation.key).of_type(target))
    found: list[tuple[Entity, Entity, tuple[object, ...]]] = []
    end = len(keys) + len(identity)
    for piece in chunked(
        [pk for _, pk in owners], size=MAX_BIND_PARAMETERS // len(keys)
    ):
        for values in await links.fetch(statement.where(match_identities(keys, piece))):
            found.append(
                (
                    (mapper, values[: len(keys)]),
                    _entity(relation.mapper, values[len(keys) : end]),
                    values[end:],
                )
            )
    return found


async def _association_rows(
    links: RowLinks, relation: RelationshipProperty[Any], owners: Sequence[Entity]
) -> list[RowId]:
    """Read the association rows a many-to-many relationship deletes.

    Args:
        links (RowLinks): Runs the reads.
        relation (RelationshipProperty[Any]): The relationship.
        owners (Sequence[Entity]): Records of one mapper.

    Returns:
        list[RowId]: Rows of the ``secondary`` table.
    """
    secondary = relation.secondary
    if not isinstance(secondary, Table):
        return []
    to_owner = list(relation.synchronize_pairs)
    to_target = list(relation.secondary_synchronize_pairs or ())
    pairs = await _related(
        links,
        relation,
        owners,
        extra=[column for column, _ in to_owner],
        extra_related=[column for column, _ in to_target],
    )
    wanted = list(dict.fromkeys(values for _, _, values in pairs))
    matched = [column for _, column in (*to_owner, *to_target)]
    identity = links.identity_columns(secondary)
    keyed = bool(secondary.primary_key.columns)
    statement = select(*identity)
    if not keyed:
        statement = statement.add_columns(func.count()).group_by(*identity)
    rows: list[RowId] = []
    for piece in chunked(wanted, size=MAX_BIND_PARAMETERS // len(matched)):
        for values in await links.fetch(
            statement.where(match_identities(matched, piece))
        ):
            association: RowId = (secondary.fullname, values[: len(identity)])
            if not keyed:
                links.weights[association] = cast("int", values[-1])
            rows.append(association)
    return rows


async def plan_orm_delete(links: RowLinks, root: Entity) -> OrmPlan:
    """Work out what the unit of work does when a record is deleted.

    Collections already loaded in the session are not looked at: a
    ``passive_deletes`` relationship is taken as not loaded.

    Args:
        links (RowLinks): Runs the reads.
        root (Entity): The record passed to ``session.delete``.

    Returns:
        OrmPlan: The plan, records in the order they were reached.
    """
    plan = OrmPlan()
    seen: dict[Entity, None] = {root: None}
    kept: list[tuple[RelationshipProperty[Any], Entity]] = []
    associations: dict[RowId, None] = {}
    frontier: list[Entity] = [root]
    while frontier:
        by_mapper: dict[Mapper[Any], list[Entity]] = defaultdict(list)
        for entity in frontier:
            by_mapper[entity[0]].append(entity)
        frontier = []
        for mapper, owners in by_mapper.items():
            for relation in _relationships(mapper):
                many_to_many = relation.direction is RelationshipDirection.MANYTOMANY
                if many_to_many and not relation.passive_deletes:
                    associations.update(
                        dict.fromkeys(await _association_rows(links, relation, owners))
                    )
                own_key = relation.direction is RelationshipDirection.MANYTOONE
                if (
                    own_key
                    and relation.post_update
                    and not relation.cascade.delete_orphan
                    and relation.passive_deletes != "all"
                ):
                    kept.extend((relation, owner) for owner in owners)
                deletes = _deletes_related(relation)
                clears = (
                    relation.direction is RelationshipDirection.ONETOMANY
                    and not relation.passive_deletes
                    and (not deletes or relation.post_update)
                )
                if not deletes and not clears:
                    continue
                for _, related, _ in await _related(links, relation, owners):
                    if clears:
                        kept.append((relation, related))
                    if deletes and related not in seen:
                        seen[related] = None
                        frontier.append(related)
    tables = await entity_rows(links, {**seen, **{e: None for _, e in kept}})
    plan.associations = list(associations)
    plan.entities = list(seen)
    for entity in plan.entities:
        skipped = _tables_left_to_the_database(entity[0])
        plan.rows[entity] = [
            row
            for name, row in reversed(tables.get(entity, {}).items())
            if name not in skipped
        ]
    for relation, entity in kept:
        if entity in seen and not relation.post_update:
            continue
        for _, column in relation.synchronize_pairs:
            if not isinstance(column, Column):
                continue
            row = tables[entity][column.table.fullname]
            if column.nullable and not column.primary_key:
                plan.cleared.add((row, column.name))
            else:
                plan.refused.add(row)
    return plan


def _column_pairs(key: ReferencingKey) -> ColumnPairs:
    """Return the column pairs of a foreign key.

    Args:
        key (ReferencingKey): The key.

    Returns:
        ColumnPairs: Referenced column and key column of each element.
    """
    return frozenset(
        (element.column, element.parent) for element in key.constraint.elements
    )


def _known_order(
    mappers: Collection[Mapper[Any]],
) -> tuple[dict[Mapper[Any], set[Mapper[Any]]], set[ColumnPairs]]:
    """Read which deletes the unit of work orders.

    It learns the order from ``relationship()``, not from foreign keys: two
    tables joined only by a key are deleted in an order that depends on the
    name of the classes. A ``post_update`` relationship says nothing either: it
    clears the key beforehand instead.

    Args:
        mappers (Collection[Mapper[Any]]): Mappers of the deleted records.

    Returns:
        tuple[dict[Mapper[Any], set[Mapper[Any]]], set[ColumnPairs]]: For
        each base mapper, itself and the ones deleted after it; and the
        column pairs of the relationships that say so.
    """
    after: dict[Mapper[Any], set[Mapper[Any]]] = {
        mapper.base_mapper: {mapper.base_mapper} for mapper in mappers
    }
    ordered: set[ColumnPairs] = set()
    for mapper in mappers:
        for relation in _relationships(mapper):
            source = relation.parent.base_mapper
            target = relation.mapper.base_mapper
            if relation.direction is RelationshipDirection.MANYTOMANY:
                continue
            if relation.post_update:
                continue
            if source is target and relation.passive_deletes:
                continue
            if source not in after or target not in after:
                continue
            ordered.add(frozenset(relation.synchronize_pairs))
            if relation.direction is RelationshipDirection.ONETOMANY:
                source, target = target, source
            after[source].add(target)
    changed = True
    while changed:
        changed = False
        for reached in after.values():
            wider = set().union(*(after[mapper] for mapper in reached))
            if not wider <= reached:
                reached |= wider
                changed = True
    return after, ordered


def order_entities(plan: OrmPlan, links: RowLinks) -> list[Entity]:
    """Put the records in the order the unit of work deletes them.

    Adds to ``plan.refused`` the rows that no order lets through: a cycle of
    records, which SQLAlchemy refuses, and a ``NO ACTION`` or ``RESTRICT`` key
    between two deleted records that no ``relationship()`` describes.

    Args:
        plan (OrmPlan): The plan.
        links (RowLinks): The references between its rows.

    Returns:
        list[Entity]: The records, referencing ones first.
    """
    owner = {row: entity for entity, rows in plan.rows.items() for row in rows}
    after, ordered = _known_order({mapper for mapper, _ in plan.entities})
    before: dict[Entity, set[Entity]] = defaultdict(set)
    for key, by_parent in links.children.items():
        described = _column_pairs(key) in ordered
        checked = key.action == RESTRICT or (
            key.action == NO_ACTION and not key.deferred
        )
        if not described and not checked:
            continue
        for parent, children in by_parent.items():
            referenced = owner.get(parent)
            if referenced is None:
                continue
            for child in children:
                referencing = owner.get(child)
                if (
                    referencing is None
                    or (
                        referencing == referenced and (child != parent or not described)
                    )
                    or (
                        not described
                        and any((child, name) in plan.cleared for name in key.local)
                    )
                ):
                    continue
                first, last = referencing[0].base_mapper, referenced[0].base_mapper
                cyclic = first in after[last]
                if described:
                    if cyclic:
                        before[referenced].add(referencing)
                elif cyclic or last not in after[first]:
                    plan.refused.add(child)
    groups: dict[frozenset[Mapper[Any]], list[Entity]] = defaultdict(list)
    for entity in plan.entities:
        groups[frozenset(after[entity[0].base_mapper])].append(entity)
    result: list[Entity] = []
    for reached in sorted(
        groups,
        key=lambda group: (
            -len(group),
            min(
                f"{e[0].class_.__module__}.{e[0].class_.__name__}"
                for e in groups[group]
            ),
        ),
    ):
        result.extend(_sorted_group(groups[reached], before, plan))
    return result


def _sorted_group(
    entities: Sequence[Entity], before: dict[Entity, set[Entity]], plan: OrmPlan
) -> list[Entity]:
    """Order records whose tables reference one another.

    Args:
        entities (Sequence[Entity]): The records.
        before (dict[Entity, set[Entity]]): For each record, the ones that
            reference it. Edges of a cycle are removed.
        plan (OrmPlan): Receives, in ``refused``, the rows of a cycle.

    Returns:
        list[Entity]: The records, referencing ones first.
    """
    while True:
        sorter = TopologicalSorter({e: before.get(e, set()) for e in entities})
        try:
            return list(sorter.static_order())
        except CycleError as error:
            cycle: list[Entity] = error.args[1]
            for entity in cycle:
                plan.refused.update(plan.rows[entity][:1])
                before[entity] -= set(cycle)


__all__: list[str] = [
    "Entity",
    "OrmPlan",
    "entity_rows",
    "find_entity",
    "order_entities",
    "plan_orm_delete",
]
