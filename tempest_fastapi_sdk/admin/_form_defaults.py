"""The checkboxes a form that creates a row starts with checked.

An unchecked box posts nothing, which the parser writes as ``False``, so the
column default never applies to it: the form has to show it. A blank box of any
other column leaves the default to the insert.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import Boolean, DefaultClause, TextClause, true
from sqlalchemy import inspect as sa_inspect

if TYPE_CHECKING:
    from sqlalchemy import Column

    from tempest_fastapi_sdk.admin.config import AdminModel

_TRUE_LITERALS: Final[frozenset[str]] = frozenset({"1", "true"})
"""What a textual ``server_default`` may say for a checkbox to start checked."""


def _server_default_is_true(column: Column[Any]) -> bool:
    """Tell whether a ``server_default`` is a plain true literal.

    Args:
        column (Column[Any]): The column.

    Returns:
        bool: ``True`` for ``sa.true()``, ``"1"`` or ``"true"``, as a string
        or ``text()``; ``False`` for any other expression.
    """
    default = column.server_default
    if not isinstance(default, DefaultClause):
        return False
    arg = default.arg
    if isinstance(arg, TextClause):
        arg = arg.text
    if isinstance(arg, str):
        return arg.strip().strip("'").lower() in _TRUE_LITERALS
    return isinstance(arg, type(true()))


def checked_by_default(admin: AdminModel[Any]) -> dict[str, str]:
    """Return the checkboxes a form that creates a row starts with checked.

    A Python default wins over a ``server_default``, as it does on insert.
    A callable default is not run.

    Args:
        admin (AdminModel[Any]): The admin whose rows the form creates.

    Returns:
        dict[str, str]: ``{column: "true"}``, the shape of a submission.
    """
    checked: dict[str, str] = {}
    for name, column in sa_inspect(admin.model).columns.items():
        if not isinstance(column.type, Boolean):
            continue
        default = column.default
        if default is None:
            is_true = _server_default_is_true(column)
        else:
            is_true = default.is_scalar and getattr(default, "arg", None) is True
        if is_true:
            checked[name] = "true"
    return checked


def is_untouched(values: Mapping[str, str], checked: Mapping[str, str]) -> bool:
    """Tell whether the blank inline row came back with nothing filled in.

    Args:
        values (Mapping[str, str]): What the row posted.
        checked (Mapping[str, str]): The boxes it showed checked
            (:func:`checked_by_default`).

    Returns:
        bool: ``True`` when every value is blank or one of those boxes.
        Unchecking one fills nothing in, so it does not count either.
    """
    return all(not value.strip() or name in checked for name, value in values.items())


__all__: list[str] = [
    "checked_by_default",
    "is_untouched",
]
