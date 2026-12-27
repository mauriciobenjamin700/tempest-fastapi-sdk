"""Upload, bulk, audit and export helpers of the admin routes.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final
from uuid import uuid4

from fastapi import (
    Request,
)
from sqlalchemy import inspect as sa_inspect

from tempest_fastapi_sdk.admin._form_defaults import checked_by_default
from tempest_fastapi_sdk.admin._router_base import (
    logger,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _filter_python_type,
)
from tempest_fastapi_sdk.admin._router_views import (
    EditableInlineBlock,
    EditableInlineRow,
)
from tempest_fastapi_sdk.admin.config import AdminModel, Inline
from tempest_fastapi_sdk.admin.forms import (
    FormField,
    build_form_fields,
    inline_editable_names,
)
from tempest_fastapi_sdk.admin.i18n import admin_text
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_EVENT,
)
from tempest_fastapi_sdk.db.audit import (
    AUDIT_REDACTED,
    AuditActionEnum,
    AuditRequestContext,
)
from tempest_fastapi_sdk.db.enum_list import TrackedEnumList
from tempest_fastapi_sdk.utils.upload import SNIFFABLE_MIMETYPES, sniff_mime

if TYPE_CHECKING:
    from tempest_fastapi_sdk.spreadsheet import CellValue

"""Hidden edit-form field carrying the ``updated_at`` the form was read at."""

_UPLOAD_CHUNK_BYTES = 1024 * 1024


def _uploaded_keys(admin: Any, data: dict[str, Any]) -> list[str]:
    """Return the storage keys :func:`_save_uploads` just wrote into ``data``.

    Args:
        admin (Any): The admin configuration.
        data (dict[str, Any]): The parsed submission, after the uploads.

    Returns:
        list[str]: One key per upload field that received a file.
    """
    return [str(data[name]) for name in admin.upload_fields if data.get(name)]


async def _discard_uploads(admin: Any, keys: list[str]) -> None:
    """Delete files stored by a submission that was then refused.

    Best effort: the row was never written, so nothing points at the file;
    a failed delete is logged and the response goes on.

    Args:
        admin (Any): The admin configuration (owner of ``upload_storage``).
        keys (list[str]): The keys to remove.
    """
    for key in keys:
        try:
            await admin.upload_storage.delete(key)
        except Exception:
            logger.exception("Admin could not delete orphan upload %r", key)


async def _save_uploads(
    admin: Any,
    form: Any,
    data: dict[str, Any],
    *,
    creating: bool,
    locale: str,
) -> dict[str, str]:
    """Persist uploaded files and inject their storage keys into ``data``.

    For each configured upload field, a posted file is streamed to
    ``admin.upload_storage`` and the returned key is written to
    ``data[field]``. When no file is posted, the field is left untouched
    (so an edit keeps its current value); on create, a missing file for a
    non-nullable column is reported as a required-field error.

    A field listed in ``admin.upload_accept`` is checked before anything is
    written: the declared content type must be listed and, when a listed
    type is one :func:`~tempest_fastapi_sdk.utils.sniff_mime` recognises, the
    first bytes must sniff as a listed type. A refused file is a field
    error and is never stored.

    Args:
        admin (Any): The admin configuration.
        form (Any): The parsed multipart form (Starlette ``FormData``).
        data (dict[str, Any]): The model kwargs being built (mutated).
        creating (bool): Whether this is a create (vs edit) submission.
        locale (str): Language of the field errors.

    Returns:
        dict[str, str]: Field → error message for missing or refused files.
    """
    errors: dict[str, str] = {}
    if not admin.upload_fields:
        return errors
    columns = sa_inspect(admin.model).columns
    for name in admin.upload_fields:
        upload = form.get(name)
        filename = getattr(upload, "filename", None)
        if upload is not None and filename:
            content_type = (
                getattr(upload, "content_type", None) or "application/octet-stream"
            )
            first: bytes = await upload.read(_UPLOAD_CHUNK_BYTES)
            refusal = _upload_refusal(
                admin.upload_accept.get(name), content_type, first, locale=locale
            )
            if refusal is not None:
                errors[name] = refusal
                continue

            async def _chunks(source: Any = upload, head: bytes = first) -> Any:
                if head:
                    yield head
                while True:
                    chunk = await source.read(_UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    yield chunk

            key = f"{admin.get_slug()}/{name}/{uuid4().hex}{Path(filename).suffix}"
            result = await admin.upload_storage.write_stream(
                key, _chunks(), content_type=content_type
            )
            data[name] = result.key
        elif creating:
            column = columns.get(name)
            if column is not None and not column.nullable:
                errors[name] = admin_text(locale, "form.error.required")
    return errors


def _upload_refusal(
    accept: list[str] | None, content_type: str, head: bytes, *, locale: str
) -> str | None:
    """Tell why an upload is refused by its field's accepted types.

    Args:
        accept (list[str] | None): The field's ``upload_accept`` entry;
            ``None`` accepts anything.
        content_type (str): The type the browser declared.
        head (bytes): The file's first bytes.
        locale (str): Language of the field error.

    Returns:
        str | None: The field error, or ``None`` when the file is accepted.
    """
    if accept is None:
        return None
    message = admin_text(locale, "form.error.upload_type", types=", ".join(accept))
    if content_type.split(";")[0].strip().lower() not in accept:
        return message
    if set(accept) & SNIFFABLE_MIMETYPES and sniff_mime(head) not in accept:
        return message
    return None


_ACTION_INPUT_FIELD: Final[str] = "action_input"

"""Hidden marker of a submitted custom-action input form.

The list's bulk ``POST`` lacks it, so an action declared with ``schema``
answers its form; the form's own ``POST`` carries it and runs the action.
"""


def _bulk_confirm_text(label: str, *, dangerous: bool, locale: str) -> str:
    """Write the confirm prompt the list shows before running a bulk action.

    Args:
        label (str): The action's label.
        dangerous (bool): Whether the action is destructive
            (:attr:`~tempest_fastapi_sdk.admin.actions.AdminAction.dangerous`,
            and the built-in delete).
        locale (str): Language of the prompt.

    Returns:
        str: The generic prompt for a plain action; for a dangerous one, a
        prompt that names the action and says it cannot be undone.
    """
    if not dangerous:
        return admin_text(locale, "list.bulk_confirm")
    return admin_text(locale, "list.bulk_confirm_dangerous", label=label)


def _bulk_actions(admin: Any, locale: str) -> list[tuple[str, str, str]]:
    """Return the bulk actions available for ``admin``.

    Activation toggles need ``can_edit`` and ``can_toggle_active`` (every
    model carries the ``is_active`` flag from ``BaseModel``); delete needs
    ``can_delete``. The permission check on top of these flags is
    ``_permitted_bulk_actions``, inside :func:`make_admin_router`.

    Args:
        admin (Any): The admin configuration.
        locale (str): Language of the built-in labels and prompts; a custom
            action keeps the label it was declared with.

    Returns:
        list[tuple[str, str, str]]: ``(value, label, confirm)`` per action
        (empty when no mutation is permitted); ``confirm`` is the prompt
        the list shows before submitting it (:func:`_bulk_confirm_text`).

    Notes:
        Custom actions are namespaced as ``custom:<name>`` so their values
        can never collide with the built-in ones.
    """
    actions: list[tuple[str, str, str]] = []
    plain = _bulk_confirm_text("", dangerous=False, locale=locale)
    if admin.can_edit and admin.can_toggle_active:
        actions.append(("activate", admin_text(locale, "list.activate"), plain))
        actions.append(("deactivate", admin_text(locale, "list.deactivate"), plain))
    if admin.can_edit and admin.bulk_edit_fields:
        actions.append((_BULK_EDIT_ACTION, admin_text(locale, "list.bulk_edit"), plain))
    if admin.can_delete:
        delete_label = admin_text(locale, "common.delete")
        actions.append(
            (
                "delete",
                delete_label,
                _bulk_confirm_text(delete_label, dangerous=True, locale=locale),
            )
        )
    for action in admin.custom_actions():
        actions.append(
            (
                f"custom:{action.name}",
                action.label,
                _bulk_confirm_text(
                    action.label, dangerous=action.dangerous, locale=locale
                ),
            )
        )
    return actions


_AUDIT_FIELDS = ("created_at", "updated_at", "created_by", "updated_by")

#: Cap on audit-history rows rendered in the detail view.
_AUDIT_HISTORY_LIMIT = 50

#: Cap on options returned by an autocomplete FK search.
_AUTOCOMPLETE_LIMIT = 20

#: Cap on child rows rendered per inline on the detail view.
_INLINE_ROW_LIMIT = 50

_ACTIVITY_SCAN_FACTOR: Final[int] = 10

"""Audit rows read per table for each entry the dashboard feed shows.

The feed drops entries whose row the principal's ``row_scope`` hides, so it
reads more than it shows; with ``recent_activity=20`` it reads up to 200
entries per audit table. When the scope hides more than that share of the
newest entries, the feed shows fewer than ``recent_activity``.
"""

_FORMULA_CELLS_SHOWN: Final[int] = 5

"""Cells named in the import error about formulas without a cached value."""

_BULK_EDIT_ACTION: Final[str] = "bulk_edit"

"""Value of the "Edit field" entry of the list's bulk-action menu."""

_BULK_FIELD: Final[str] = "bulk_field"

"""Form field naming the column a bulk edit sets."""

_BULK_INPUT_FIELD: Final[str] = "bulk_input"

"""Marker of the bulk-edit form that carries the value to apply."""


def _prefix_row_fields(key: str, fields: list[FormField]) -> list[FormField]:
    """Namespace each form field's name for one formset row.

    Args:
        key (str): The row key (child id, or ``newN`` for a blank row).
        fields (list[FormField]): The child's form fields.

    Returns:
        list[FormField]: The same fields with ``name`` rewritten to
        ``row.<key>.<field>`` so rows don't collide in the POST body.
    """
    for form_field in fields:
        form_field.name = f"row.{key}.{form_field.name}"
    return fields


def _build_editable_inline(
    inline: Inline,
    child_admin: AdminModel[Any],
    children: list[Any],
    form_action: str,
    submitted_rows: list[tuple[str, dict[str, str], dict[str, str]]] | None,
    *,
    can_create: bool,
    can_delete: bool,
    locale: str,
) -> EditableInlineBlock:
    """Package one editable inline as an in-place formset block.

    Args:
        inline (Inline): The inline config.
        child_admin (AdminModel[Any]): The child's registered admin.
        children (list[Any]): The child rows referencing the parent.
        form_action (str): The POST URL the formset submits to.
        submitted_rows (list[...] | None): On an error re-render, the
            submitted ``(rowkey, values, errors)`` per row, so inputs show
            what the user typed with per-field errors.
        can_create (bool): Whether the blank add row is rendered — the
            child admin's ``can_create`` and the principal's ``CREATE``.
        can_delete (bool): Whether the per-row delete box is rendered —
            the inline's and the child admin's ``can_delete`` and the
            principal's ``DELETE``.
        locale (str): Language of the field errors.

    Returns:
        EditableInlineBlock: The template-ready editable inline block.

    Notes:
        The parent foreign key is dropped from the field list: it is implied
        by the row being edited and must never become a formset input.
    """
    names = [n for n in inline_editable_names(child_admin) if n != inline.fk_field]
    headers = [
        form_field.label
        for form_field in build_form_fields(child_admin, only=names, locale=locale)
    ]
    submitted_map = {key: (values, errs) for key, values, errs in submitted_rows or []}
    rows: list[EditableInlineRow] = []
    for child in children[:_INLINE_ROW_LIMIT]:
        key = str(getattr(child, "id", ""))
        if key in submitted_map:
            values, errs = submitted_map[key]
            fields = build_form_fields(
                child_admin, submitted=values, errors=errs, only=names, locale=locale
            )
        else:
            fields = build_form_fields(
                child_admin, instance=child, only=names, locale=locale
            )
        rows.append(
            {"key": key, "fields": _prefix_row_fields(key, fields), "is_new": False}
        )
    new_count = 0
    for key, (values, errs) in submitted_map.items():
        if key.startswith("new") and can_create:
            fields = build_form_fields(
                child_admin, submitted=values, errors=errs, only=names, locale=locale
            )
            rows.append(
                {"key": key, "fields": _prefix_row_fields(key, fields), "is_new": True}
            )
            new_count += 1
    new_row: EditableInlineRow | None = None
    if can_create:
        blank_key = f"new{new_count}"
        blank_fields = build_form_fields(
            child_admin,
            submitted=checked_by_default(child_admin),
            only=names,
            locale=locale,
        )
        new_row = {
            "key": blank_key,
            "fields": _prefix_row_fields(blank_key, blank_fields),
        }
    return {
        "label": inline.get_label(),
        "editable": True,
        "columns": headers,
        "rows": rows,
        "new_row": new_row,
        "can_delete": can_delete,
        "form_action": form_action,
        "total": len(children),
        "truncated": len(children) > _INLINE_ROW_LIMIT,
    }


def _format_audit_changes(action: str, changes: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize a stored audit ``changes`` blob into uniform rows.

    ``BaseAuditLogModel`` stores ``{"after": {...}}`` for create,
    ``{"before": {...}}`` for delete, and ``{field: {"before", "after"}}``
    for update. This flattens all three into
    ``[{"field", "before", "after"}, ...]`` so the template renders one
    table regardless of action. A list or an object becomes its JSON text.

    Args:
        action (str): The audit action value (``create`` / ``update`` /
            ``delete``).
        changes (dict[str, Any]): The stored diff blob.

    Returns:
        list[dict[str, Any]]: One row per changed field, sorted by name.
    """
    rows: list[dict[str, Any]] = []
    if action == "create":
        after = changes.get("after", {})
        rows = [{"field": k, "before": None, "after": v} for k, v in after.items()]
    elif action == "delete":
        before = changes.get("before", {})
        rows = [{"field": k, "before": v, "after": None} for k, v in before.items()]
    else:
        for field, delta in changes.items():
            if isinstance(delta, dict):
                rows.append(
                    {
                        "field": field,
                        "before": delta.get("before"),
                        "after": delta.get("after"),
                    }
                )
    for row in rows:
        for side in ("before", "after"):
            if isinstance(row[side], list | dict):
                row[side] = json.dumps(row[side], ensure_ascii=False)
    return sorted(rows, key=lambda row: str(row["field"]))


def _audit_event_name(entry: Any) -> str | None:
    """Return the event name an audit entry records, if any.

    Args:
        entry (Any): A row of the admin's ``audit_model``.

    Returns:
        str | None: The ``event`` column (with
        :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`), else
        ``context["event"]``, else ``None``.
    """
    event_name = getattr(entry, "event", None)
    if isinstance(event_name, str) and event_name:
        return event_name
    context = entry.context if isinstance(entry.context, dict) else {}
    named = context.get("event")
    return named if isinstance(named, str) else None


def _audit_value_for_form(admin: Any, field: str, stored: Any) -> Any:
    """Turn a value an audit snapshot stored back into a column value.

    :func:`~tempest_fastapi_sdk.db.audit.snapshot_model` stores datetimes,
    dates and times as ISO 8601 text and UUIDs and decimals as text; the
    form renders a datetime through the operator's timezone only when it
    is a ``datetime``, so the temporal ones are parsed back. A value that
    no longer parses is left as stored, and the save reports it.

    Args:
        admin (Any): The admin configuration.
        field (str): The column name.
        stored (Any): The value from the audit entry.

    Returns:
        Any: The value to pre-fill.
    """
    if not isinstance(stored, str):
        return stored
    py = _filter_python_type(admin, field)
    try:
        if py is not None and issubclass(py, datetime):
            return datetime.fromisoformat(stored)
        if py is not None and issubclass(py, date):
            return date.fromisoformat(stored)
        if py is not None and issubclass(py, time):
            return time.fromisoformat(stored)
    except ValueError:
        return stored
    return stored


def _restorable_values(admin: Any, instance: Any, entry: Any) -> dict[str, Any]:
    """Return the previous values an ``update`` audit entry can restore.

    Only columns the row's edit form takes are restored; upload and
    password columns, hidden columns (``exclude_fields`` and the model's
    secrets), read-only ones and values the audit redacted
    (:data:`~tempest_fastapi_sdk.db.audit.AUDIT_REDACTED`) are left as the
    row has them now.

    Args:
        admin (Any): The admin configuration.
        instance (Any): The row, as stored now.
        entry (Any): A row of the admin's ``audit_model``.

    Returns:
        dict[str, Any]: ``{column: previous value}``; empty for any entry
        that is not an ``update`` or that changed none of those columns.
    """
    if entry.action != AuditActionEnum.UPDATE.value or not isinstance(
        entry.changes, dict
    ):
        return {}
    editable = set(admin.editable_field_names(instance=instance))
    editable -= set(admin.upload_fields)
    editable -= admin.hidden_field_names()
    values: dict[str, Any] = {}
    for field in sorted(entry.changes):
        delta = entry.changes[field]
        if field not in editable or not isinstance(delta, dict):
            continue
        if "before" not in delta or delta["before"] == AUDIT_REDACTED:
            continue
        values[field] = _audit_value_for_form(admin, field, delta["before"])
    return values


class _RestoredRow:
    """The stored row with some columns read from an audit entry instead.

    Handed to the edit form's field builder as the row to pre-fill, so the
    restored columns show their previous value and every other column its
    current one.
    """

    def __init__(self, instance: Any, values: dict[str, Any]) -> None:
        """Initialize the view.

        Args:
            instance (Any): The stored row.
            values (dict[str, Any]): Column → previous value.
        """
        self._instance: Any = instance
        self._values: dict[str, Any] = values

    def __getattr__(self, name: str) -> Any:
        """Read a restored value, falling back to the stored row.

        Args:
            name (str): The attribute name.

        Returns:
            Any: The previous value for a restored column, the stored
            attribute otherwise.
        """
        values: dict[str, Any] = self.__dict__.get("_values", {})
        if name in values:
            return values[name]
        return getattr(self.__dict__["_instance"], name)


def _impersonation_audit_entry(
    audit_model: Any,
    request: Request,
    *,
    entity: str,
    entity_id: str,
    operator_id: str,
    operator_name: str,
    trusted_ip_header: str | None,
    event_name: str = ADMIN_IMPERSONATION_EVENT,
    reason: str | None = None,
) -> Any:
    """Build the audit entry recording one impersonation.

    The entry is an ``event`` on the target row, authored by the operator.
    An audit table with :class:`~tempest_fastapi_sdk.db.audit.AuditRequestMixin`
    gets the event name and the request's IP and user agent in their own
    columns; any other keeps the name under ``context["event"]``.

    Args:
        audit_model (Any): The admin's ``audit_model``.
        request (Request): The confirming request.
        entity (str): The target's model name.
        entity_id (str): The target's id.
        operator_id (str): The operator's principal id.
        operator_name (str): The operator's display name.
        trusted_ip_header (str | None): The router's trusted IP header.
        event_name (str): :data:`ADMIN_IMPERSONATION_EVENT` for the attempt,
            :data:`ADMIN_IMPERSONATION_FAILED_EVENT` when the handler failed.
        reason (str | None): Why it failed, stored in ``context["reason"]``.

    Returns:
        Any: The unsaved audit row.
    """
    columns = {column.key for column in sa_inspect(audit_model).columns}
    has_origin = {"event", "ip", "user_agent"} <= columns
    return audit_model.new_entry(
        entity=entity,
        entity_id=entity_id,
        action=AuditActionEnum.EVENT,
        changes={},
        actor=operator_id,
        context={
            "event": event_name,
            "operator": operator_name,
            **({"reason": reason} if reason is not None else {}),
        },
        event=event_name if has_origin else None,
        request_context=(
            AuditRequestContext.from_request(
                request, trusted_ip_header=trusted_ip_header
            )
            if has_origin
            else None
        ),
    )


def _stamp_audit(instance: Any, actor_id: str, *, creating: bool) -> None:
    """Stamp ``created_by`` / ``updated_by`` with the acting admin.

    No-op for models without the audit columns (``AuditMixin``) or when
    ``actor_id`` is not a UUID.

    Args:
        instance (Any): The row being created or edited.
        actor_id (str): The acting principal's id.
        creating (bool): ``True`` on create (stamps both columns),
            ``False`` on edit (stamps ``updated_by`` only).
    """
    from uuid import UUID

    try:
        actor = UUID(actor_id)
    except (ValueError, TypeError):
        return
    if creating and hasattr(instance, "created_by"):
        instance.created_by = actor
    if hasattr(instance, "updated_by"):
        instance.updated_by = actor


def _export_value(value: Any) -> Any:
    """Normalize a column value for export serialization.

    Args:
        value (Any): The raw ORM attribute value.

    Returns:
        Any: ``None`` untouched (so CSV emits blank / JSON emits null);
        ``datetime`` as ISO 8601; everything else stringified for CSV
        safety but JSON-native scalars (bool/int/float) preserved by the
        caller. A list of enum members becomes the JSON array the column
        stores, which the CSV import reads back.
    """
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, TrackedEnumList):
        return json.dumps(value.json_values(), ensure_ascii=False)
    return str(value)


_CSV_FORMULA_TRIGGERS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")

"""Leading characters a spreadsheet reads as the start of a formula.

The set OWASP lists for CSV injection. A cell starting with one of them
is written with a leading ``'`` so Excel, LibreOffice and Google Sheets
show it as text instead of evaluating it.
"""

_CSV_EMBEDDED_FORMULA_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<=[;\r\n])(\"*)(?=[=+\-@\t\r])"
)

"""A formula trigger that starts a new cell inside one CSV value.

Excel in locales whose list separator is ``;`` (pt-BR, de-DE) splits a
``.csv`` on ``;``, and there a ``"`` only quotes at the start of a field,
so the comma-mode quoting of the writer does not hold the value together.
A line break inside a value also ends the record in that mode. The trigger
right after a ``;``, ``\r`` or ``\n`` — past any ``"`` that would open a
quoted field — is therefore a cell start too, and gets the same ``'``.
"""


def _csv_cell(value: Any) -> Any:
    """Neutralize a CSV cell a spreadsheet would evaluate as a formula.

    Only text is touched: a number keeps its sign (``-5`` is an ``int``,
    ``Decimal("-7.25")`` is written as ``-7.25``), while a stored string such
    as ``=HYPERLINK(...)`` or ``-5`` gains a leading ``'``. A trigger that
    follows a ``;`` or a line break inside the text gains a ``'`` as well
    (``x;=cmd`` becomes ``x;'=cmd``): Excel with ``;`` as list separator
    opens the file split there, and that piece would be a cell of its own.
    The JSON export is left alone, since no spreadsheet evaluates it.

    Args:
        value (Any): The raw ORM attribute value.

    Returns:
        Any: The exported scalar, with any formula start prefixed by ``'``.
    """
    if isinstance(value, Decimal) and value.is_finite():
        return str(value)
    exported = _export_value(value)
    if not isinstance(exported, str):
        return exported
    exported = _CSV_EMBEDDED_FORMULA_RE.sub(r"\1'", exported)
    if exported.startswith(_CSV_FORMULA_TRIGGERS):
        return f"'{exported}"
    return exported


def _to_csv(columns: list[str], items: list[Any]) -> str:
    """Serialize ``items`` to a CSV document with a header row.

    Every cell goes through :func:`_csv_cell`, so a value that would open
    as a live formula in a spreadsheet is written as text.

    Args:
        columns (list[str]): Column keys (header + value order).
        items (list[Any]): ORM rows.

    Returns:
        str: The CSV text.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(columns)
    for instance in items:
        writer.writerow([_csv_cell(getattr(instance, col, None)) for col in columns])
    return buffer.getvalue()


def _to_json(columns: list[str], items: list[Any]) -> str:
    """Serialize ``items`` to a JSON array of column→value objects.

    Args:
        columns (list[str]): Column keys.
        items (list[Any]): ORM rows.

    Returns:
        str: The JSON text.
    """

    def cell(value: object) -> object:
        """Keep a list of enum members an array instead of text.

        Args:
            value (object): The raw ORM attribute value.

        Returns:
            object: The value to serialize.
        """
        if isinstance(value, TrackedEnumList):
            return value.json_values()
        return _export_value(value)

    rows = [
        {col: cell(getattr(instance, col, None)) for col in columns}
        for instance in items
    ]
    return json.dumps(rows, ensure_ascii=False, default=str)


def _xlsx_cell(value: Any) -> CellValue:
    """Normalize a column value for an ``.xlsx`` cell.

    The same text as the CSV export (:func:`_export_value`: datetimes as
    ISO 8601, so the stored UTC instant is written as it is), except that a
    ``Decimal`` stays a number. No ``'`` prefix: a text cell of an
    ``.xlsx`` is never evaluated, and :class:`SheetWriter` keeps a string
    that starts with ``=`` as text.

    Args:
        value (Any): The raw ORM attribute value.

    Returns:
        CellValue: The value to write.
    """
    if isinstance(value, Decimal):
        return value
    exported: CellValue = _export_value(value)
    return exported


"""Query parameters a filter link drops: paging restarts, a flash is spent."""
