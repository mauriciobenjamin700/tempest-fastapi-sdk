"""Sub-configurations of an admin model and the normalizers they share.

:class:`Inline`, :class:`Lens` and :class:`RelatedCount` are re-exported by
:mod:`tempest_fastapi_sdk.admin.config`, which is where consumers import them
from; the split only keeps that module under the repository's file-size
ceiling.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any, TypeVar

from sqlalchemy.inspection import inspect
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import UnaryExpression

from tempest_fastapi_sdk.db.model import BaseModel

if TYPE_CHECKING:
    from tempest_fastapi_sdk.admin.config import ChoiceSource, FieldRef, OrderRef

ModelT = TypeVar("ModelT", bound=BaseModel)
"""The SQLAlchemy model an admin configuration manages."""


class Inline:
    """A related child model surfaced on the parent's detail view.

    Django's ``TabularInline`` analog: the detail view of the parent
    lists the child rows that point back at it (via ``fk_field``) as a
    compact table, with a link to each child's own admin and an "Add"
    link that pre-fills the parent foreign key. The child model must
    have its own registered :class:`AdminModel` for the links to work
    (the inline reuses the child admin's ``list_display`` and CRUD
    routes); without it, the rows still render read-only.

    When ``editable`` is set, the same rows render as an in-place
    formset (one row of inputs per child, plus one blank row to add
    another) posting back to the parent's detail view — no navigation to
    the child admin. Editing an inline requires the child model to have
    its own registered :class:`AdminModel` (the formset reuses its
    editable fields, minus upload/autocomplete columns, which stay on the
    child's own form) and that admin's ``can_edit``; ``can_delete`` adds a
    per-row delete checkbox (gated on the child admin's ``can_delete``).

    Attributes:
        model (type[BaseModel]): The child model class.
        fk_field (str): The child column that references the parent.
        list_display (list[str] | None): Columns to show; falls back to
            the child admin's ``list_display`` (or every column).
        label (str | None): Section heading; defaults to the model name.
        editable (bool): Render the rows as an editable in-place formset.
        can_delete (bool): Show a per-row delete checkbox (editable only).
    """

    def __init__(
        self,
        model: type[BaseModel],
        fk_field: FieldRef,
        *,
        list_display: Sequence[FieldRef] | None = None,
        label: str | None = None,
        editable: bool = False,
        can_delete: bool = False,
    ) -> None:
        """Build the inline config. See class docstring.

        Args:
            model (type[BaseModel]): The child model class.
            fk_field (FieldRef): The child column referencing the parent.
            list_display (Sequence[FieldRef] | None): Columns to show.
            label (str | None): Section heading.
            editable (bool): Render an in-place editable formset instead of
                a read-only table.
            can_delete (bool): Add a per-row delete checkbox (only when
                ``editable`` and the child admin allows deletion).

        Raises:
            TypeError: When ``model`` is not a ``BaseModel`` subclass.
        """
        if not isinstance(model, type) or not issubclass(model, BaseModel):
            raise TypeError("Inline `model` must be a subclass of BaseModel")
        self.model: type[BaseModel] = model
        self.fk_field: str = _field_key(fk_field)
        self.list_display: list[str] | None = (
            None if list_display is None else _normalize_fields(list_display)
        )
        self.label: str | None = label
        self.editable: bool = editable
        self.can_delete: bool = can_delete

    def get_slug(self) -> str:
        """Return the child model's admin slug (its table name).

        Returns:
            str: The table name used to look the child admin up.
        """
        return self.model.get_table_name()

    def get_label(self) -> str:
        """Return the section heading for this inline.

        Returns:
            str: The configured label, or a name derived from the model.
        """
        return self.label or f"{self.model.__name__}"


class Lens:
    """A named, saved list-view preset (Nova-style lens).

    A lens bundles a set of filters and an optional ordering under a
    label. On the list view lenses render as tabs; clicking one applies
    its filters (ANDed with the user's search/filters) and ordering. A
    "support triage" lens might pin ``{"status": "open", "priority__gte": 3}``
    sorted by oldest-first, so an operator reaches the working set in one
    click instead of re-entering filters.

    Attributes:
        name (str): The lens identifier; its slug (lowercased,
            spaces→hyphens) is the ``?lens=`` value.
        filters (dict[str, Any]): Column name to the value the tab's rows must
            match, ANDed into the query, e.g.
            ``{"user_id": 1234, "is_active": True}``. A list is ``IN``, ``None`` is
            ``IS NULL``, and a ``<column>__<op>`` key applies an operator
            (``{"price__gte": 10}``); every convention is listed on
            :class:`~tempest_fastapi_sdk.BaseRepository`. An unknown column or
            operator makes :class:`AdminModel` raise ``ValueError`` at construction.
        order_by (str | None): Column to order by; ``-col`` for
            descending. Applied unless the user clicked a column sort.
        label (str | None): Tab label; defaults to ``name``.
    """

    def __init__(
        self,
        name: str,
        *,
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        label: str | None = None,
    ) -> None:
        """Build a lens. See class docstring.

        Args:
            name (str): The lens identifier.
            filters (dict[str, Any] | None): Column name to the value the tab's rows
                must match, ANDed together, e.g.
                ``{"user_id": 1234, "is_active": True}``. A list is ``IN``, ``None``
                is ``IS NULL``, and a ``<column>__<op>`` key applies an operator
                (``{"price__gte": 10}``); every convention is listed on
                :class:`~tempest_fastapi_sdk.BaseRepository`. An unknown column or
                operator makes :class:`AdminModel` raise ``ValueError`` at construction.
            order_by (str | None): Ordering column (``-col`` = desc).
            label (str | None): Tab label.
        """
        self.name: str = name
        self.filters: dict[str, Any] = dict(filters or {})
        self.order_by: str | None = order_by
        self.label: str | None = label

    def slug(self) -> str:
        """Return the URL slug (``?lens=`` value) for this lens.

        Returns:
            str: Lowercased name with non-alphanumeric runs hyphenated.
        """
        return "-".join(
            "".join(c if c.isalnum() else " " for c in self.name).split()
        ).lower()

    def get_label(self) -> str:
        """Return the tab label.

        Returns:
            str: The configured label, or the name.
        """
        return self.label or self.name


class RelatedCount:
    """A list-view column counting the child rows that point at each row.

    Declared on the **parent** admin with the child's foreign-key column
    (``RelatedCount(OrderModel.user_id, label="Orders")`` on the users
    admin). The list renders one extra column holding, per row, how many
    child rows reference it. The counts of a page come from **one**
    ``SELECT fk, COUNT(*) ... WHERE fk IN (<page ids>) GROUP BY fk``, never
    one query per row, and that query carries the child admin's
    ``row_scope``, so the number covers only the children the principal
    reaches.

    When the child model has its own registered :class:`AdminModel` and the
    principal may ``VIEW`` it, the count links to the child's list filtered
    by the parent (``?filter_<fk>=<id>``). A child the principal may not
    ``VIEW`` drops the column altogether: the number is that model's data,
    whichever page shows it. A child with no registered admin is asked
    through a throwaway ``AdminModel(child)``, like an :class:`Inline`, and
    renders the count without a link.

    Attributes:
        model (type[BaseModel]): The child model, read from the column.
        fk_field (str): The child column that references the parent.
        label (str | None): Column heading; defaults to the child's plural
            name.
        target_table (str): The parent table the column references.
        target_column (str): The parent column it references (``id``).
    """

    def __init__(
        self, fk: InstrumentedAttribute[Any], *, label: str | None = None
    ) -> None:
        """Build the related count. See class docstring.

        Args:
            fk (InstrumentedAttribute[Any]): The child's foreign-key column,
                as a mapped attribute (``OrderModel.user_id``) so the child
                model is known.
            label (str | None): Column heading.

        Raises:
            TypeError: When ``fk`` is not a mapped column attribute of a
                ``BaseModel`` subclass.
            ValueError: When the column carries no ``ForeignKey``.
        """
        owner = getattr(fk, "class_", None)
        key = getattr(fk, "key", None)
        if (
            not isinstance(owner, type)
            or not issubclass(owner, BaseModel)
            or not isinstance(key, str)
        ):
            raise TypeError(
                "RelatedCount takes the child's foreign-key column as a mapped "
                "attribute, e.g. RelatedCount(OrderModel.user_id)"
            )
        column = inspect(owner).columns.get(key)
        if column is None or not column.foreign_keys:
            raise ValueError(
                f"RelatedCount column {owner.__name__}.{key} has no ForeignKey"
            )
        self.model: type[BaseModel] = owner
        self.fk_field: str = key
        self.label: str | None = label
        target = next(iter(column.foreign_keys)).column
        self.target_table: str = target.table.name
        self.target_column: str = target.name

    def get_slug(self) -> str:
        """Return the child model's admin slug (its table name).

        Returns:
            str: The table name used to look the child admin up.
        """
        return self.model.get_table_name()

    def key(self) -> str:
        """Return the identifier of this count among the parent's counts.

        Returns:
            str: ``<child table>.<fk column>``.
        """
        return f"{self.get_slug()}.{self.fk_field}"


def _field_key(ref: FieldRef) -> str:
    """Resolve a field reference to its column key.

    Args:
        ref (FieldRef): A mapped attribute or its string key.

    Returns:
        str: The column key.

    Raises:
        TypeError: When ``ref`` is neither a string nor a mapped
            attribute exposing a ``key``.
    """
    if isinstance(ref, str):
        return ref
    key = getattr(ref, "key", None)
    if not isinstance(key, str):
        raise TypeError(
            f"Expected a column attribute or string, got {ref!r}",
        )
    return key


def _choice_options(source: ChoiceSource) -> list[tuple[str, str]]:
    """Turn one ``choices`` entry into ``(value, label)`` pairs.

    Args:
        source (ChoiceSource): An ``Enum`` class, or a sequence of strings
            or ``(value, label)`` pairs.

    Returns:
        list[tuple[str, str]]: The options, in declaration order.

    Raises:
        ValueError: When the source is empty.
    """
    from tempest_fastapi_sdk.admin.display import humanize_field

    if isinstance(source, type) and issubclass(source, Enum):
        options = [
            (str(member.value), humanize_field(member.name)) for member in source
        ]
    else:
        options = [
            (str(item[0]), str(item[1]))
            if isinstance(item, tuple)
            else (str(item), str(item))
            for item in source
        ]
    if not options:
        raise ValueError("AdminModel `choices` entries need at least one value")
    return options


def _normalize_choices(
    model: type[BaseModel], choices: Mapping[FieldRef, ChoiceSource]
) -> dict[str, list[tuple[str, str]]]:
    """Resolve the ``choices`` mapping to column keys and option lists.

    Args:
        model (type[BaseModel]): The admin's model.
        choices (Mapping[FieldRef, ChoiceSource]): As passed by the caller.

    Returns:
        dict[str, list[tuple[str, str]]]: Column key to options.

    Raises:
        ValueError: When a key is not a column of ``model``, or an entry
            is empty.
    """
    columns = inspect(model).columns
    resolved: dict[str, list[tuple[str, str]]] = {}
    for ref, source in choices.items():
        key = _field_key(ref)
        if key not in columns:
            raise ValueError(
                f"AdminModel `choices` names {key!r}, which is not a column of "
                f"{model.__name__}"
            )
        resolved[key] = _choice_options(source)
    return resolved


def _normalize_fields(refs: Sequence[FieldRef]) -> list[str]:
    """Resolve a sequence of field references to column keys.

    Args:
        refs (Sequence[FieldRef]): The references to normalize.

    Returns:
        list[str]: The resolved column keys.
    """
    return [_field_key(ref) for ref in refs]


def _normalize_ordering(ref: OrderRef | None) -> tuple[str | None, bool]:
    """Resolve an ordering reference to a ``(column_key, ascending)`` pair.

    Args:
        ref (OrderRef | None): A column, ``desc()``/``asc()`` wrapper, or
            string column name (optionally prefixed with ``-``). ``None``
            defers to the repository default.

    Returns:
        tuple[str | None, bool]: The column key (or ``None``) and whether
        ordering is ascending.

    Raises:
        TypeError: When ``ref`` cannot be resolved to a column key.
    """
    if ref is None:
        return (None, True)
    if isinstance(ref, str):
        if ref.startswith("-"):
            return (ref[1:], False)
        return (ref, True)
    if isinstance(ref, UnaryExpression):
        ascending = ref.modifier is not operators.desc_op
        element = ref.element
        key = getattr(element, "key", None) or getattr(element, "name", None)
        if not isinstance(key, str):
            raise TypeError(f"Cannot resolve ordering column from {ref!r}")
        return (key, ascending)
    return (_field_key(ref), True)


def _humanize(value: str) -> str:
    """Convert ``CamelCase`` or ``snake_case`` to ``Title Case``.

    Args:
        value (str): The raw identifier.

    Returns:
        str: The humanized label.
    """
    out: list[str] = []
    last: str = ""
    for char in value.replace("_", " "):
        if char.isupper() and last and not last.isspace() and not last.isupper():
            out.append(" ")
        out.append(char)
        last = char
    return "".join(out).strip().title()


def _pluralize_name(name: str) -> str:
    """Pluralize the last word of an English display name.

    Covers the regular forms a model name takes: ``Category`` ->
    ``Categories`` (consonant + ``y``), ``Address`` / ``Box`` / ``Batch``
    -> ``-es``, anything else ``-s``. An irregular plural is what
    ``verbose_name_plural`` is for.

    Args:
        name (str): The singular display name.

    Returns:
        str: The plural.
    """
    lower = name.lower()
    if len(lower) > 1 and lower.endswith("y") and lower[-2] not in "aeiou":
        return f"{name[:-1]}ies"
    if lower.endswith(("s", "x", "z", "ch", "sh")):
        return f"{name}es"
    return f"{name}s"
