"""Reading of foreign keys shared by the database and the privacy packages."""

from __future__ import annotations

from sqlalchemy.sql.schema import ForeignKeyConstraint


def ondelete_action(constraint: ForeignKeyConstraint) -> str:
    """Return the normalised ``ON DELETE`` action of a foreign key.

    Args:
        constraint (ForeignKeyConstraint): The foreign key.

    Returns:
        str: The action upper-cased (``"CASCADE"``, ``"SET NULL"``), or
        ``"NO ACTION"`` when the key declares none.
    """
    return (constraint.ondelete or "NO ACTION").upper()


__all__: list[str] = [
    "ondelete_action",
]
