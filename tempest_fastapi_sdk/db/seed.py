"""Additive seeding: insert the rows a table is missing, touch nothing else.

A starting catalog (categories, plans, roles) is written once and then edited
by people, usually from the admin panel. A seed that upserts would undo those
edits on its next run; one that inserts blindly dies on the unique index.
:func:`seed_missing` does the third thing: reads the keys already stored in
one query, inserts the rows whose key is not among them, and reports both
lists. ``tempest db seed`` prints the report the project's callable returns.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import inspect, select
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
            to ``model(**row)`` for the ones inserted.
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
    entries = [dict(row) for row in rows]
    keys: list[tuple[object, ...]] = []
    for position, entry in enumerate(entries):
        missing = [column.key for column in columns if column.key not in entry]
        if missing:
            raise ValueError(
                f"seed_missing: row {position} of {model.__name__} has no "
                f"{', '.join(missing)}",
            )
        keys.append(
            tuple(
                _comparable(
                    coerce_to_column(column, entry[column.key]),
                    case_insensitive=case_insensitive,
                )
                for column in columns
            )
        )

    stored = await session.execute(select(*columns))
    present = {
        tuple(_comparable(value, case_insensitive=case_insensitive) for value in row)
        for row in stored.all()
    }

    created: list[str] = []
    skipped: list[str] = []
    for entry, identity in zip(entries, keys, strict=True):
        label = KEY_LABEL_SEPARATOR.join(str(entry[column.key]) for column in columns)
        if identity in present:
            skipped.append(label)
            continue
        present.add(identity)
        session.add(model(**entry))
        created.append(label)
    await session.flush()
    return SeedReport(
        model=model.__name__, created=tuple(created), skipped=tuple(skipped)
    )


__all__: list[str] = [
    "SeedReport",
    "seed_missing",
]
