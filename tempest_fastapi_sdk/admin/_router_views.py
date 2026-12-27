"""Shapes of the template context the admin router context builds.

Split out of ``admin/router.py`` (#1064). Each ``TypedDict`` names the keys
one template reads, so a renamed key fails ``mypy`` instead of rendering an
empty cell.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, NotRequired, TypedDict

from tempest_fastapi_sdk.admin.forms import FormField

if TYPE_CHECKING:
    from tempest_fastapi_sdk.admin.config import AdminModel


class InlineCellRow(TypedDict):
    """One child row of a read-only inline on the detail page."""

    id: str
    cells: list[tuple[str, object]]
    url: str | None


class ReadOnlyInlineBlock(TypedDict):
    """A read-only inline: the child rows listed under the parent."""

    label: str
    admin: AdminModel[Any] | None
    editable: Literal[False]
    columns: list[str]
    rows: list[InlineCellRow]
    add_url: str | None
    total: int
    truncated: bool


class EditableInlineRow(TypedDict):
    """One formset row of an editable inline.

    ``is_new`` is absent on the blank row the template clones.
    """

    key: str
    fields: list[FormField]
    is_new: NotRequired[bool]


class EditableInlineBlock(TypedDict):
    """An editable inline: a formset of the child rows."""

    label: str
    editable: Literal[True]
    columns: list[str]
    rows: list[EditableInlineRow]
    new_row: EditableInlineRow | None
    can_delete: bool
    form_action: str
    total: int
    truncated: bool


InlineBlock = ReadOnlyInlineBlock | EditableInlineBlock
"""Either kind of inline block the detail page renders."""


class M2MDetailItem(TypedDict):
    """One linked row of a many-to-many field on the detail page."""

    label: str
    url: str | None


class M2MDetailBlock(TypedDict):
    """A many-to-many field and the linked rows the operator may see."""

    name: str
    items: list[M2MDetailItem]


class RelatedCountCell(TypedDict):
    """The count of child rows of one listed parent."""

    count: int
    url: str | None


class RelatedCountColumn(TypedDict):
    """A ``RelatedCount`` column of the list page."""

    label: str
    cells: list[RelatedCountCell]


class ActivityEntry(TypedDict):
    """One entry of the dashboard's recent-activity feed."""

    at: datetime
    action: str
    model: str
    label: str | None
    url: str | None
    actor: str | None


class FilterShortcut(TypedDict):
    """A preset period link of a date filter."""

    label: str
    url: str
    active: bool


class FilterOption(TypedDict):
    """One option of a select filter."""

    value: str
    label: str
    selected: bool


class FilterSpec(TypedDict):
    """One filter of the list sidebar.

    ``type`` picks the control: ``daterange`` carries ``value_from``,
    ``value_to`` and ``shortcuts``; ``select`` carries ``options``; ``text``
    carries ``value``.
    """

    field: str
    label: str
    type: Literal["daterange", "select", "text"]
    value_from: NotRequired[str]
    value_to: NotRequired[str]
    shortcuts: NotRequired[list[FilterShortcut]]
    options: NotRequired[list[FilterOption]]
    value: NotRequired[str]
