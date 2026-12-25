"""Random schemas with rows, and a real delete to compare a prediction with.

Shared by the SQLite and the PostgreSQL side of the differential test of
``deletion_impact``. A seed gives one schema: tables with foreign keys of every
``ON DELETE`` action (composite, self-referencing, cyclic, deferred), a table
without a primary key, a joined subclass, a many-to-many table without a model,
and relationships with every cascade the unit of work treats differently.
"""

from __future__ import annotations

import random
import warnings
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import (
    Column,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    select,
    text,
)
from sqlalchemy.exc import CircularDependencyError, IntegrityError, SAWarning
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import DeclarativeBase, configure_mappers, relationship

from tempest_fastapi_sdk.db import DeletionImpact, deletion_impact

ACTIONS: tuple[str | None, ...] = (
    None,
    "RESTRICT",
    "CASCADE",
    "CASCADE",
    "CASCADE",
    "SET NULL",
    "SET NULL",
)


@dataclass
class Schema:
    """One generated schema.

    Attributes:
        base (type[DeclarativeBase]): The declarative base.
        models (list[type[Any]]): Mapped classes, parents first.
        rows (list[tuple[Table, dict[str, Any]]]): Rows to insert.
        updates (list[tuple[Table, int, dict[str, Any]]]): Keys to set after
            every row exists.
    """

    base: type[DeclarativeBase]
    models: list[type[Any]] = field(default_factory=list)
    rows: list[tuple[Table, dict[str, Any]]] = field(default_factory=list)
    updates: list[tuple[Table, int, dict[str, Any]]] = field(default_factory=list)


def _relationships(
    rng: random.Random,
    links: list[tuple[int, int, str, bool, bool]],
    attributes: list[dict[str, Any]],
) -> None:
    """Describe every foreign key with a relationship on one side or both.

    Args:
        rng (random.Random): Source of choices.
        links (list[tuple[int, int, str, bool, bool]]): Child index, parent
            index, key column, whether it is nullable and whether the key is
            composite.
        attributes (list[dict[str, Any]]): Class bodies, filled in place.
    """
    for child, parent, column, nullable, composite in links:
        names = [column, "scope"] if composite else [column]
        many = f"{column}_items_{child}"
        one = f"{column}_ref"
        sides = rng.choice(["many", "one", "both"])
        keys = [f"M{child}.{name}" for name in names]
        targets = [f"M{parent}.{name}" for name in ("id", "scope")[: len(names)]]
        condition = "and_({})".format(
            ", ".join(
                f"foreign({key}) == remote({target})"
                for key, target in zip(keys, targets, strict=True)
            )
        )
        reverse = "and_({})".format(
            ", ".join(
                f"remote(foreign({key})) == {target}"
                for key, target in zip(keys, targets, strict=True)
            )
        )
        if sides != "one":
            cascade, passive = rng.choice(
                [
                    ("save-update, merge", False),
                    ("save-update, merge", True),
                    ("save-update, merge", "all"),
                    ("all, delete-orphan", False),
                    ("all, delete-orphan", True),
                    ("all", False),
                ]
            )
            attributes[parent][many] = relationship(
                f"M{child}",
                primaryjoin=reverse,
                cascade=cascade,
                passive_deletes=passive,
                viewonly=False,
                back_populates=one if sides == "both" else None,
            )
        if sides != "many":
            attributes[child][one] = relationship(
                f"M{parent}",
                primaryjoin=condition,
                cascade=rng.choice(["save-update, merge"] * 5 + ["all"]),
                post_update=nullable and not composite and rng.random() < 0.15,
                back_populates=many if sides == "both" else None,
            )
        if rng.random() < 0.2:
            attributes[parent][f"{many}_view"] = relationship(
                f"M{child}", primaryjoin=reverse, viewonly=True
            )


def build_schema(seed: int) -> Schema:
    """Generate the schema and the rows of a seed.

    Args:
        seed (int): The seed.

    Returns:
        Schema: The schema.
    """
    rng = random.Random(seed)

    class Base(DeclarativeBase):
        """Fresh registry for one seed."""

        metadata = MetaData()

    schema = Schema(base=Base)
    count = rng.randint(3, 6)
    attributes: list[dict[str, Any]] = []
    links: list[tuple[int, int, str, bool, bool]] = []
    for index in range(count):
        body: dict[str, Any] = {
            "__tablename__": f"t{index}",
            "id": Column(Integer, primary_key=True, autoincrement=False),
            "scope": Column(Integer, nullable=False),
        }
        constraints: list[Any] = [UniqueConstraint("id", "scope")]
        for number in range(rng.randint(0 if index == 0 else 1, 3)):
            backwards = rng.random() < 0.2
            parent = rng.randrange(count) if backwards else rng.randrange(index + 1)
            action = rng.choice(ACTIONS)
            nullable = parent >= index or rng.random() < 0.6
            composite = rng.random() < 0.15 and action != "SET NULL"
            column = f"k{number}"
            deferred = action is None and rng.random() < 0.3
            body[column] = Column(Integer, nullable=nullable)
            local = [column, "scope"] if composite else [column]
            constraints.append(
                ForeignKeyConstraint(
                    local,
                    [f"t{parent}.{name}" for name in ("id", "scope")[: len(local)]],
                    ondelete=action,
                    name=f"fk_{index}_{number}",
                    deferrable=True if deferred else None,
                    initially="DEFERRED" if deferred else None,
                )
            )
            links.append((index, parent, column, nullable, composite))
        rng.shuffle(constraints)
        body["__table_args__"] = tuple(constraints)
        attributes.append(body)
    inherits = rng.random() < 0.5
    if inherits:
        attributes[0]["kind"] = Column(String(10), nullable=False)
        attributes[0]["__mapper_args__"] = {
            "polymorphic_on": "kind",
            "polymorphic_identity": "base",
        }
    _relationships(rng, links, attributes)
    keyless = Table(
        "keyless",
        Base.metadata,
        Column("a", Integer),
        Column("b", Integer),
        Column("note", String(5)),
        ForeignKeyConstraint(["a"], ["t0.id"], ondelete=rng.choice(ACTIONS)),
        ForeignKeyConstraint(["b"], ["t1.id"], ondelete=rng.choice(ACTIONS)),
    )
    pairs = Table(
        "pairs",
        Base.metadata,
        Column("a", Integer, primary_key=True),
        Column("b", Integer, primary_key=True),
        ForeignKeyConstraint(
            ["a"], ["t0.id"], ondelete=rng.choice([None, "CASCADE"]), name="pa"
        ),
        ForeignKeyConstraint(
            ["b"], ["t2.id"], ondelete=rng.choice([None, "CASCADE"]), name="pb"
        ),
    )
    two_sided = rng.random() < 0.3
    if two_sided or rng.random() < 0.6:
        attributes[0]["pairs"] = relationship(
            "M2",
            back_populates="pairs_back" if two_sided else None,
            secondary=pairs,
            cascade=rng.choice(["save-update, merge", "all"]),
            passive_deletes=rng.random() < 0.3,
        )
    if two_sided:
        attributes[2]["pairs_back"] = relationship(
            "M0", secondary=pairs, back_populates="pairs"
        )
    for index, body in enumerate(attributes):
        schema.models.append(type(f"M{index}", (Base,), body))
    if inherits:
        passive = rng.random() < 0.3
        schema.models.append(
            type(
                "Sub",
                (schema.models[0],),
                {
                    "__tablename__": "sub",
                    "base_id": Column(Integer, primary_key=True, autoincrement=False),
                    "__table_args__": (
                        ForeignKeyConstraint(
                            ["base_id"],
                            ["t0.id"],
                            ondelete="CASCADE" if passive else rng.choice(ACTIONS[:3]),
                            name="fk_sub",
                        ),
                    ),
                    "__mapper_args__": {
                        "polymorphic_identity": "sub",
                        "passive_deletes": passive,
                    },
                },
            )
        )
    configure_mappers()
    size = rng.randint(1, 5)
    for index, model in enumerate(schema.models[:count]):
        table = model.__table__
        for row_id in range(1, size + 1):
            values: dict[str, Any] = {"id": row_id, "scope": 1}
            later: dict[str, Any] = {}
            for child, parent, column, nullable, _ in links:
                if child != index:
                    continue
                value = (
                    None if nullable and rng.random() < 0.3 else rng.randint(1, size)
                )
                if parent < index:
                    values[column] = value
                elif value is not None:
                    later[column] = value
            if index == 0 and inherits:
                values["kind"] = rng.choice(["base", "sub"])
            schema.rows.append((table, values))
            if later:
                schema.updates.append((table, row_id, later))
            if values.get("kind") == "sub":
                schema.rows.append((Base.metadata.tables["sub"], {"base_id": row_id}))
    for number in range(rng.randint(0, 6)):
        schema.rows.append(
            (
                keyless,
                {
                    "a": rng.choice([None, rng.randint(1, size)]),
                    "b": rng.choice([None, rng.randint(1, size)]),
                    "note": str(number),
                },
            )
        )
    for a in range(1, size + 1):
        for b in range(1, size + 1):
            if rng.random() < 0.25:
                schema.rows.append((pairs, {"a": a, "b": b}))
    return schema


async def snapshot(
    session: AsyncSession, metadata: MetaData
) -> dict[str, list[tuple[Any, ...]]]:
    """Read every row of every table.

    Args:
        session (AsyncSession): The session.
        metadata (MetaData): The tables.

    Returns:
        dict[str, list[tuple[Any, ...]]]: Rows by table name.
    """
    return {
        name: [tuple(row) for row in await session.execute(select(table))]
        for name, table in metadata.tables.items()
    }


def compare_snapshots(
    metadata: MetaData,
    before: dict[str, list[tuple[Any, ...]]],
    after: dict[str, list[tuple[Any, ...]]],
    own: set[tuple[str, int]],
) -> tuple[dict[str, int], dict[str, int]]:
    """Count what a real delete removed and detached.

    Args:
        metadata (MetaData): The tables.
        before (dict[str, list[tuple[Any, ...]]]): Rows before.
        after (dict[str, list[tuple[Any, ...]]]): Rows after.
        own (set[tuple[str, int]]): Table and key of the record itself.

    Returns:
        tuple[dict[str, int], dict[str, int]]: Deleted and detached rows by
        table.
    """
    deleted: Counter[str] = Counter()
    detached: Counter[str] = Counter()
    for name, table in metadata.tables.items():
        keys = list(table.primary_key.columns) or [table.c.note]
        positions = [list(table.columns).index(key) for key in keys]
        was = {tuple(row[i] for i in positions): row for row in before[name]}
        now = {tuple(row[i] for i in positions): row for row in after[name]}
        for key, row in was.items():
            if key not in now:
                deleted[name] += (name, key[0]) not in own
            elif now[key] != row:
                detached[name] += 1
    deleted, detached = +deleted, +detached
    return dict(deleted), dict(detached)


async def check_seed(engine: AsyncEngine, seed: int) -> list[str]:
    """Predict and perform the delete of every record of a schema.

    Args:
        engine (AsyncEngine): An empty database, left with the schema in it.
        seed (int): The seed.

    Returns:
        list[str]: One line per record and way of deleting: ``ok``,
        ``blocked`` (both agree that the delete fails) or ``WRONG``.
    """
    outcomes: list[str] = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SAWarning)
        schema = build_schema(seed)
        metadata = schema.base.metadata
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
            for table, values in schema.rows:
                await connection.execute(table.insert().values(**values))
            for table, row_id, values in schema.updates:
                await connection.execute(
                    table.update().where(table.c.id == row_id).values(**values)
                )
        for model in schema.models:
            async with AsyncSession(engine) as session:
                ids = list(await session.scalars(select(model.id)))
            for row_id in ids:
                for orm_cascade in (False, True):
                    outcome = await check_record(
                        engine, metadata, model, row_id, orm_cascade=orm_cascade
                    )
                    way = "orm" if orm_cascade else "db"
                    outcomes.append(f"seed {seed} {way}: {outcome}")
        schema.base.registry.dispose()
    return outcomes


async def check_record(
    engine: AsyncEngine,
    metadata: MetaData,
    model: type[Any],
    row_id: int,
    *,
    orm_cascade: bool,
) -> str:
    """Compare one prediction with one real delete, then roll it back.

    Args:
        engine (AsyncEngine): The database.
        metadata (MetaData): The tables.
        model (type[Any]): The model of the record.
        row_id (int): Its id.
        orm_cascade (bool): Which way of deleting to use.

    Returns:
        str: ``ok``, ``blocked`` or ``WRONG`` with the details.
    """
    async with AsyncSession(engine) as session:
        impact: DeletionImpact = await deletion_impact(
            session, model, row_id, orm_cascade=orm_cascade
        )
        assert not session.identity_map
        before = await snapshot(session, metadata)
    failure = ""
    after = before
    async with AsyncSession(engine) as session:
        try:
            if orm_cascade:
                await session.delete(await session.get_one(model, row_id))
                await session.flush()
            else:
                key = next(iter(model.__table__.primary_key))
                await session.execute(model.__table__.delete().where(key == row_id))
            await _check_deferred(session)
            after = await snapshot(session, metadata)
        except (IntegrityError, CircularDependencyError, AssertionError) as error:
            failure = f"{type(error).__name__}: {error}".split("\n")[0]
        await session.rollback()
    label = f"{model.__name__}#{row_id}"
    if failure and impact.blocked:
        return "blocked"
    if failure or impact.blocked:
        return f"WRONG {label}: real={failure or 'deleted'} predicted={impact}"
    own = {(model.__tablename__, row_id)}
    if model.__tablename__ in ("t0", "sub"):
        own = {("t0", row_id), ("sub", row_id)}
    real = compare_snapshots(metadata, before, after, own)
    if real != (impact.deleted, impact.detached):
        return f"WRONG {label}: real={real} predicted={impact}"
    return "ok"


async def _check_deferred(session: AsyncSession) -> None:
    """Run now the checks that ``COMMIT`` would run.

    Args:
        session (AsyncSession): The session that deleted.

    Raises:
        IntegrityError: A deferred key was left dangling.
    """
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        return
    dangling = (await session.execute(text("PRAGMA foreign_key_check"))).all()
    if dangling:
        raise IntegrityError("COMMIT", None, Exception(f"deferred: {dangling}"))
