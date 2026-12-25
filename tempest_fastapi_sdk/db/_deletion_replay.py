"""Replay a ``DELETE`` in memory, in the order the database would run it.

Whether a ``NO ACTION`` or ``RESTRICT`` key refuses a delete that also removes
the referencing row depends on which of the two happens first:

* PostgreSQL queues the triggers of every deleted row and runs them first in,
  first out; the triggers of one row run in the order of their names, which
  follow the creation of the constraints.
* SQLite runs the actions of a row before it moves to the next one, from the
  last declared key to the first, and checks ``NO ACTION`` when the statement
  ends.

``tests/db/test_deletion_impact_differential.py`` compares the replay with the
real delete on both.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from typing import cast

from sqlalchemy import text

from tempest_fastapi_sdk.db._deletion_links import (
    CASCADE,
    NO_ACTION,
    SET_DEFAULT,
    SET_NULL,
    ReferencingKey,
    RowId,
    RowLinks,
)
from tempest_fastapi_sdk.db.enum_migrations import SQLITE_DIALECT
from tempest_fastapi_sdk.db.search import POSTGRESQL_DIALECT

_POSTGRESQL_ORDER = text(
    """
    SELECT child.relname, child_schema.nspname,
           pg_table_is_visible(child.oid), parent.relname,
           ARRAY(SELECT attribute.attname::text
                   FROM pg_attribute AS attribute
                  WHERE attribute.attrelid = con.conrelid
                    AND attribute.attnum = ANY (con.conkey)),
           action.tgname::text
      FROM pg_constraint AS con
      JOIN pg_class AS child ON child.oid = con.conrelid
      JOIN pg_namespace AS child_schema ON child_schema.oid = child.relnamespace
      JOIN pg_class AS parent ON parent.oid = con.confrelid
      JOIN pg_trigger AS action
        ON action.tgconstraint = con.oid AND action.tgrelid = con.confrelid
     WHERE con.contype = 'f' AND (action.tgtype & 8) <> 0
    """
)
"""Name of the ``ON DELETE`` trigger of every foreign key (``tgtype & 8``)."""

_SQLITE_ORDER = text(
    """
    SELECT item.name, item.rowid, link.id, link."table", link."from"
      FROM sqlite_master AS item, pragma_foreign_key_list(item.name) AS link
     WHERE item.type = 'table'
    """
)
"""Position of every foreign key; ``id`` 0 is the last one declared."""


def order_matters(links: RowLinks) -> bool:
    """Tell whether a row that may be deleted is also held by another key.

    Args:
        links (RowLinks): The references.

    Returns:
        bool: ``False`` when every order gives the same result, and the
        catalog does not need to be read.
    """
    return any(
        child in links.reachable
        for key, by_parent in links.children.items()
        if key.action != CASCADE
        for children in by_parent.values()
        for child in children
    )


async def sort_keys(links: RowLinks, dialect: str) -> None:
    """Put ``links.keys`` in the order the database runs their actions.

    A key the catalog does not have keeps its place in the metadata, after
    the others.

    Args:
        links (RowLinks): Runs the read; its ``keys`` are sorted in place.
        dialect (str): The SQLAlchemy dialect name. Only PostgreSQL and
            SQLite are read; any other keeps the order of the metadata.
    """
    ranks: dict[tuple[str, str, frozenset[str]], tuple[str, int, int]] = {}
    if dialect == POSTGRESQL_DIALECT:
        triggers = cast(
            "list[tuple[str, str, bool, str, list[str], str]]",
            await links.fetch(_POSTGRESQL_ORDER),
        )
        for child, schema, visible, parent, columns, trigger in triggers:
            ranks[f"{schema}.{child}", parent, frozenset(columns)] = (trigger, 0, 0)
            if visible:
                ranks[child, parent, frozenset(columns)] = (trigger, 0, 0)
    elif dialect == SQLITE_DIALECT:
        members: dict[tuple[str, int, int, str], set[str]] = {}
        declared = cast(
            "list[tuple[str, int, int, str, str]]", await links.fetch(_SQLITE_ORDER)
        )
        for child, position, number, parent, column in declared:
            members.setdefault((child, position, number, parent), set()).add(column)
        for (child, position, number, parent), names in members.items():
            ranks[child, parent, frozenset(names)] = ("", -position, number)
    if not ranks:
        return
    unknown = (chr(0x10FFFF), 0, 0)
    for keys in links.keys.values():
        keys.sort(
            key=lambda key: ranks.get(
                (key.child.fullname, key.parent.name, key.local), unknown
            )
        )


@dataclass
class DeletionReplay:
    """State of the rows while a delete is replayed.

    A refusal is recorded and the replay goes on as if it had not happened,
    so one call reports every row in the way.

    Attributes:
        links (RowLinks): The references between rows.
        queued (bool): Run the actions first in, first out, as PostgreSQL
            does, instead of row by row.
        cleared (set[tuple[RowId, str]]): Columns already set to ``NULL``.
        removed (set[RowId]): Rows deleted so far.
        detached (set[RowId]): Rows that lost a reference.
        blocking (set[RowId]): Rows that refuse the delete.
    """

    links: RowLinks
    queued: bool
    cleared: set[tuple[RowId, str]]
    removed: set[RowId] = field(default_factory=set)
    detached: set[RowId] = field(default_factory=set)
    blocking: set[RowId] = field(default_factory=set)

    def _references(self, key: ReferencingKey, row: RowId) -> list[RowId]:
        """List the rows that still reference a row through a key.

        Args:
            key (ReferencingKey): The key.
            row (RowId): The referenced row.

        Returns:
            list[RowId]: The rows neither deleted nor detached.
        """
        return [
            child
            for child in self.links.children.get(key, {}).get(row, ())
            if child not in self.removed
            and not any((child, name) in self.cleared for name in key.local)
        ]

    def _keys(self, row: RowId) -> Collection[ReferencingKey]:
        """List the keys that reference the table of a row.

        Args:
            row (RowId): The row.

        Returns:
            Collection[ReferencingKey]: The keys, in the order they run.
        """
        return self.links.keys.get(row[0], [])

    def _hold(self, key: ReferencingKey, row: RowId) -> None:
        """Apply a key that does not cascade to the rows referencing a row.

        Args:
            key (ReferencingKey): The key.
            row (RowId): The deleted row.
        """
        for child in self._references(key, row):
            if key.action in (SET_NULL, SET_DEFAULT) and not key.refuses_clearing:
                self.detached.add(child)
                self.cleared.update((child, name) for name in key.cleared)
            else:
                self.blocking.add(child)

    def _waits(self, key: ReferencingKey) -> bool:
        """Tell whether a key is checked after the actions have run.

        Args:
            key (ReferencingKey): The key.

        Returns:
            bool: ``True`` for a deferred key, and for every ``NO ACTION``
            key outside PostgreSQL.
        """
        return key.action == NO_ACTION and (key.deferred or not self.queued)

    def delete(self, row: RowId) -> None:
        """Replay one ``DELETE`` statement on one row.

        Args:
            row (RowId): The row. Nothing happens when an earlier statement
                already removed it.
        """
        if row in self.removed:
            return
        if self.queued:
            self._run_queued(row)
            return
        for removed in self._run_nested(row):
            self._check(removed, deferred=False)

    def commit(self) -> None:
        """Check the keys that wait for ``COMMIT``."""
        for row in self.removed:
            self._check(row, deferred=True)

    def _check(self, row: RowId, *, deferred: bool) -> None:
        """Refuse the rows left pointing at a deleted row.

        Args:
            row (RowId): The deleted row.
            deferred (bool): Which keys to look at.
        """
        for key in self._keys(row):
            if self._waits(key) and key.deferred is deferred:
                self.blocking.update(self._references(key, row))

    def _run_queued(self, row: RowId) -> None:
        """Delete a row and run the actions first in, first out.

        Args:
            row (RowId): The row.
        """
        self.removed.add(row)
        queue: deque[RowId] = deque([row])
        while queue:
            current = queue.popleft()
            for key in self._keys(current):
                if key.action == CASCADE:
                    children = self._references(key, current)
                    self.removed.update(children)
                    queue.extend(children)
                elif not self._waits(key):
                    self._hold(key, current)

    def _run_nested(self, row: RowId) -> list[RowId]:
        """Delete a row and run its actions before the next row's.

        Args:
            row (RowId): The row.

        Returns:
            list[RowId]: Every row the statement removed.
        """
        removed = [row]
        self.removed.add(row)
        stack: list[Iterator[RowId]] = [self._actions(row)]
        while stack:
            child = next(stack[-1], None)
            if child is None:
                stack.pop()
            elif child not in self.removed:
                self.removed.add(child)
                removed.append(child)
                stack.append(self._actions(child))
        return removed

    def _actions(self, row: RowId) -> Iterator[RowId]:
        """Run the actions of a deleted row, stopping at each cascade.

        Args:
            row (RowId): The deleted row.

        Yields:
            RowId: The next row to delete.
        """
        for key in self._keys(row):
            if key.action == CASCADE:
                yield from self._references(key, row)
            elif not self._waits(key):
                self._hold(key, row)


__all__: list[str] = [
    "DeletionReplay",
    "order_matters",
    "sort_keys",
]
