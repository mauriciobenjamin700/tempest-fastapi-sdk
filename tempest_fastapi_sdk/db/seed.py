"""Additive seeding: insert the rows a table is missing, touch nothing else.

A starting catalog (categories, plans, roles) is written once and then edited
by people, usually from the admin panel. A seed that upserts would undo those
edits on its next run; one that inserts blindly dies on the unique index.
:func:`seed_missing` does the third thing: reads the keys already stored in
one query, inserts the rows whose key is not among them, and reports both
lists. ``tempest db seed`` prints the report the project's callable returns.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import CHAR, Dialect, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, Mapper

from tempest_fastapi_sdk.db._coercion import coerce_to_column

KEY_LABEL_SEPARATOR: str = " / "
"""Joins the values of a composite key in a :class:`SeedReport`."""


@dataclass(frozen=True, slots=True)
class SeedReport:
    """What one :func:`seed_missing` call did to one table.

    Attributes:
        model (str): Class name of the seeded model.
        created (tuple[str, ...]): Keys of the rows inserted, in the order
            they were given. A composite key reads ``"a / b"``.
        skipped (tuple[str, ...]): Keys of the rows left alone because a row
            with that key was already there.
    """

    model: str
    created: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()

    def render(self) -> str:
        """Format the report for a terminal.

        Returns:
            str: One summary line, plus one line naming the created rows
            when there are any.
        """
        summary = (
            f"{self.model}: {len(self.created)} created, "
            f"{len(self.skipped)} already present"
        )
        if not self.created:
            return summary
        return f"{summary}\n  + {', '.join(self.created)}"


def _key_columns(
    model: type[object], key: str | Sequence[str]
) -> list[InstrumentedAttribute[Any]]:
    """Resolve the key names to mapped columns of the model.

    Args:
        model (type[object]): The mapped class.
        key (str | Sequence[str]): One column name, or several.

    Returns:
        list[InstrumentedAttribute[Any]]: The columns, in the given order.

    Raises:
        ValueError: When no name is given, or one is not a mapped column.
    """
    names = [key] if isinstance(key, str) else [*key]
    mapper = cast("Mapper[object]", inspect(model))
    unknown = [name for name in names if name not in mapper.columns]
    if unknown or not names:
        raise ValueError(
            f"seed_missing: key must name columns of {model.__name__}; "
            f"got {unknown or 'none'}",
        )
    return [getattr(model, name) for name in names]


def _comparable(value: object, *, case_insensitive: bool) -> object:
    """Fold a key value the way the comparison needs it.

    ``str.lower`` rather than ``str.casefold``: a case-insensitive unique
    index is written over ``lower(column)``, and folding further than it does
    would skip a row the index accepts (``"straße"`` and ``"STRASSE"``).

    Args:
        value (object): One value of a key.
        case_insensitive (bool): Whether text is compared without case.

    Returns:
        object: The value to compare.
    """
    if case_insensitive and isinstance(value, str):
        return value.lower()
    return value


def _as_sent(
    column: InstrumentedAttribute[Any], dialect: Dialect
) -> Callable[[object], object]:
    """Build the conversion a value goes through on its way to the database.

    Comparing both sides after it is what makes a value equal to itself once
    stored: SQLite keeps no timezone, so an aware ``datetime`` comes back
    naive, and a ``TypeDecorator`` may rewrite what it is given.

    Args:
        column (InstrumentedAttribute[Any]): A key column.
        dialect (Dialect): The dialect the rows are written with.

    Returns:
        Callable[[object], object]: The column type's own bind conversion,
        without the spaces PostgreSQL pads a ``CHAR(n)`` with.
    """
    convert = column.type.dialect_impl(dialect).bind_processor(dialect)
    padded = isinstance(column.type, CHAR)

    def sent(value: object) -> object:
        bound: object = convert(value) if convert is not None else value
        return bound.rstrip(" ") if padded and isinstance(bound, str) else bound

    return sent


def _spellings(
    values: Iterable[object],
    conversions: Sequence[Callable[[object], object]],
    *,
    case_insensitive: bool,
) -> set[tuple[str, tuple[object, ...]]]:
    """Return the two ways a key can match another one.

    Args:
        values (Iterable[object]): One value per key column.
        conversions (Sequence[Callable[[object], object]]): :func:`_as_sent`
            of each key column.
        case_insensitive (bool): Whether text is compared without case.

    Returns:
        set[tuple[str, tuple[object, ...]]]: The key as the model holds it and
        as the database is sent it. Two keys are the same when either agrees:
        the second covers a value stored in another form, the first a column
        type that never sends the same thing twice, such as an encrypted one.
    """
    given = [*values]
    sent = [convert(value) for convert, value in zip(conversions, given, strict=True)]
    return {
        (
            form,
            tuple(
                _comparable(value, case_insensitive=case_insensitive) for value in key
            ),
        )
        for form, key in (("given", given), ("sent", sent))
    }


async def seed_missing(
    session: AsyncSession,
    model: type[object],
    rows: Iterable[Mapping[str, object]],
    *,
    key: str | Sequence[str],
    case_insensitive: bool = False,
) -> SeedReport:
    """Insert the rows whose key the table does not have yet.

    A row whose key is already stored is skipped whole, even when its other
    columns differ: the stored one may have been edited since, and this never
    writes to it. Two given rows with the same key insert the first and skip
    the second.

    The keys are read in **one** query over the whole table, so this is meant
    for a catalog, not for a table with millions of rows. The new rows are
    flushed, not committed: the transaction belongs to the caller, and a later
    call on the same session sees them.

    Example:

        >>> async def seed(session: AsyncSession) -> SeedReport:
        ...     return await seed_missing(
        ...         session,
        ...         CategoryModel,
        ...         rows=[{"name": "Sertanejo"}, {"name": "Forró"}],
        ...         key="name",
        ...         case_insensitive=True,
        ...     )

    Args:
        session (AsyncSession): The session to read and insert with.
        model (type[object]): The mapped class.
        rows (Iterable[Mapping[str, object]]): Column values per row, passed
            to ``model(**row)``. Every row is built, and only the missing ones
            are added to the session: the key is read from the instance, so a
            ``@validates`` that rewrites it is taken into account.
        key (str | Sequence[str]): The column, or the columns together, that
            tell whether a row is already there. A string aimed at a typed
            column is converted (``"pending"`` to the enum member, text to a
            ``UUID``) before comparing.
        case_insensitive (bool): Compare text without case. Set it when the
            table's unique index does (``lower(name)``): comparing exactly
            would try to insert ``Sertanejo`` beside ``SERTANEJO`` and the
            whole run would fail on the index.

    Returns:
        SeedReport: The keys created and the keys skipped.

    Raises:
        ValueError: When ``key`` names no mapped column, a row lacks one of
            the key columns, or a key value does not fit its column.
        IntegrityError: When the database refuses a new row.
    """
    columns = _key_columns(model, key)
    dialect = session.get_bind(cast("Mapper[object]", inspect(model))).dialect
    conversions = [_as_sent(column, dialect) for column in columns]

    entries = [dict(row) for row in rows]
    instances: list[object] = []
    keys: list[set[tuple[str, tuple[object, ...]]]] = []
    for position, entry in enumerate(entries):
        missing = [column.key for column in columns if column.key not in entry]
        if missing:
            raise ValueError(
                f"seed_missing: row {position} of {model.__name__} has no "
                f"{', '.join(missing)}",
            )
        instance = model(**entry)
        instances.append(instance)
        keys.append(
            _spellings(
                (
                    coerce_to_column(column, getattr(instance, column.key))
                    for column in columns
                ),
                conversions,
                case_insensitive=case_insensitive,
            )
        )

    stored = await session.execute(select(*columns))
    present: set[tuple[str, tuple[object, ...]]] = set()
    for row in stored.all():
        present |= _spellings(row, conversions, case_insensitive=case_insensitive)

    created: list[str] = []
    skipped: list[str] = []
    for entry, instance, identity in zip(entries, instances, keys, strict=True):
        label = KEY_LABEL_SEPARATOR.join(str(entry[column.key]) for column in columns)
        if identity & present:
            skipped.append(label)
            continue
        present |= identity
        session.add(instance)
        created.append(label)
    await session.flush()
    return SeedReport(
        model=model.__name__, created=tuple(created), skipped=tuple(skipped)
    )


__all__: list[str] = [
    "SeedReport",
    "seed_missing",
]
