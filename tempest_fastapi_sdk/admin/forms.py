"""Form-field introspection + submission parsing for the admin CRUD views.

Turns a model's mapped columns into typed widget descriptors the
template renders, and parses a posted form back into coerced Python
values. Kept separate from the router so the (fiddly) type handling is
unit-testable in isolation.
"""

from __future__ import annotations

import datetime as _dt
import json as _json
import types as _types
import uuid as _uuid
from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, Any, Union, get_args, get_origin

from pydantic import BaseModel as PydanticModel
from pydantic import SecretStr, ValidationError
from sqlalchemy import JSON
from sqlalchemy import inspect as sa_inspect

from tempest_fastapi_sdk.admin.display import enum_list_error, humanize_field
from tempest_fastapi_sdk.admin.i18n import DEFAULT_ADMIN_LOCALE, admin_text
from tempest_fastapi_sdk.db.enum_list import (
    EnumList,
    TrackedEnumList,
    UnknownEnumValueError,
    UnreadableEnumList,
)
from tempest_fastapi_sdk.utils.password import PasswordUtils, check_password_policy

_DEFAULT_PASSWORD_COLUMN: str = "hashed_password"
"""The column ``BaseUserModel.set_password`` writes.

``set_password`` hashes into this specific attribute, so it is only the
right setter for this column; a second password column on the same model
is hashed directly instead.
"""

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from sqlalchemy import Column

    from tempest_fastapi_sdk.admin.config import AdminModel


@dataclass
class FormField:
    """A single rendered form control.

    Attributes:
        name (str): Column key (form field name).
        label (str): Human-readable label.
        widget (str): One of ``text`` / ``textarea`` / ``number`` /
            ``checkbox`` / ``datetime`` / ``date`` / ``select`` /
            ``file`` / ``password`` / ``multiselect``.
        value (Any): Value to pre-fill (string for most widgets; the list
            of selected ids for ``multiselect``).
        required (bool): Whether the field is mandatory.
        checked (bool): Checkbox state (``checkbox`` widget only).
        step (str | None): ``step`` attribute for ``number`` widgets.
        options (list[tuple[str, str]]): ``(value, label)`` pairs for
            ``select`` widgets.
        error (str | None): Per-field validation error, if any.
        autocomplete_url (str | None): For the ``autocomplete`` widget,
            the HTMX search endpoint backing the input. Set by the
            router (needs the prefix + slug).
        display_label (str): For the ``autocomplete`` widget, the label
            of the currently-selected row shown in the search box.
        timezone (str | None): For a ``datetime`` widget on an admin
            with a ``display_timezone``, the zone the box is read in.
            The template shows it next to the label, because
            ``<input type="datetime-local">`` carries no offset and the
            operator has no other way to know which zone the value
            means.
        accept (str | None): For a ``file`` widget, the ``accept=`` value
            (comma-joined ``AdminModel.upload_accept`` types).
        accepted_values (list[str] | None): For the ``json`` widget of an
            :class:`~tempest_fastapi_sdk.db.EnumList` column, the values the
            list takes, each written as JSON; ``None`` for any other field.
    """

    name: str
    label: str
    widget: str
    value: Any = ""
    required: bool = False
    checked: bool = False
    step: str | None = None
    options: list[tuple[str, str]] = field(default_factory=list)
    error: str | None = None
    timezone: str | None = None
    autocomplete_url: str | None = None
    display_label: str = ""
    accept: str | None = None
    accepted_values: list[str] | None = None


def _password_label(name: str) -> str:
    """Label a password box by what the operator types, not by the column.

    ``hashed_password`` humanizes to ``Hashed Password``, which describes
    what the column stores and contradicts what the box takes — the field
    accepts plaintext. The stored/typed distinction is exactly the one
    this widget exists to hide, so the label drops the ``hashed_`` prefix.

    Args:
        name (str): The column key.

    Returns:
        str: The label to render.
    """
    return humanize_field(name.removeprefix("hashed_"))


def _python_type(column: Column[Any]) -> type:
    """Best-effort Python type for a column, defaulting to ``str``.

    Args:
        column (Column[Any]): The mapped column.

    Returns:
        type: The column's Python type (or ``str`` when undeterminable).
    """
    try:
        return column.type.python_type
    except (NotImplementedError, AttributeError):
        return str


def _widget_for(
    column: Column[Any], py: type
) -> tuple[str, str | None, list[tuple[str, str]]]:
    """Map a column to ``(widget, step, options)``.

    Args:
        column (Column[Any]): The mapped column.
        py (type): The column's Python type.

    Returns:
        tuple[str, str | None, list[tuple[str, str]]]: Widget name, the
        ``number`` step (or ``None``), and ``select`` options.

    Notes:
        Two checks are order-sensitive. ``JSON`` columns are matched first
        because their ``python_type`` is undefined, so they would otherwise
        fall through to a plain text input. An
        :class:`~tempest_fastapi_sdk.db.EnumList` takes the same box: a
        multi-select would lose the order and the repetitions it stores.
        And ``datetime`` is matched before ``date``, since it is a subclass
        and the ``date`` branch would swallow it.
    """
    if isinstance(column.type, JSON | EnumList):
        return ("json", None, [])
    if py is bool:
        return ("checkbox", None, [])
    if isinstance(py, type) and issubclass(py, Enum):
        return (
            "select",
            None,
            [(str(member.value), humanize_field(member.name)) for member in py],
        )
    if py is int:
        return ("number", "1", [])
    if py is float or py is Decimal:
        return ("number", "any", [])
    if py is _dt.datetime:
        return ("datetime", None, [])
    if py is _dt.date:
        return ("date", None, [])
    if py is _dt.time:
        return ("time", None, [])
    if py is str:
        length = getattr(column.type, "length", None)
        if length is None or length > 255:
            return ("textarea", None, [])
        return ("text", None, [])
    return ("text", None, [])


def json_form_value(value: object) -> object:
    """Return what ``json.dumps`` writes for the value of a ``json`` widget.

    Args:
        value (object): The attribute value.

    Returns:
        object: The stored values for a list of enum members, anything else
        unchanged.
    """
    return value.json_values() if isinstance(value, TrackedEnumList) else value


def _is_optional(column: Column[Any]) -> bool:
    """Whether a column can be left blank (nullable or defaulted).

    Args:
        column (Column[Any]): The mapped column.

    Returns:
        bool: ``True`` when the column is nullable or carries a default.
    """
    return (
        bool(column.nullable)
        or column.default is not None
        or (column.server_default is not None)
    )


def fk_fields(admin: AdminModel[Any]) -> dict[str, str]:
    """Return editable foreign-key columns as ``{field: target_table}``.

    Args:
        admin (AdminModel[Any]): The admin configuration.

    Returns:
        dict[str, str]: Mapping of FK column key → referenced table name.
    """
    columns = sa_inspect(admin.model).columns
    out: dict[str, str] = {}
    for name in admin.editable_field_names():
        column = columns.get(name)
        if column is None or not column.foreign_keys:
            continue
        fk = next(iter(column.foreign_keys))
        out[name] = fk.column.table.name
    return out


def fk_label(admin: AdminModel[Any], instance: object) -> str:
    """Build a human label for a referenced row (Django ``__str__`` analog).

    Prefers the referenced admin's first search field, then a common
    display attribute, then the primary key. A search field or display
    attribute the referenced admin hides
    (:meth:`AdminModel.hidden_field_names`) is skipped: the label is
    rendered in *another* model's form and select, where the referenced
    admin's ``exclude_fields`` would not otherwise reach.

    Args:
        admin (AdminModel[Any]): The referenced model's admin config.
        instance (object): The referenced row.

    Returns:
        str: A label for the option.
    """
    hidden = admin.hidden_field_names()
    for fname in admin.search_fields:
        if fname in hidden:
            continue
        value = getattr(instance, fname, None)
        if value:
            return str(value)
    for attr in ("name", "title", "email", "label"):
        if attr in hidden:
            continue
        value = getattr(instance, attr, None)
        if value:
            return str(value)
    return str(getattr(instance, "id", instance))


def inline_editable_names(admin: AdminModel[Any]) -> list[str]:
    """Return the editable fields safe to render in an inline formset.

    Drops upload, autocomplete and password fields — those need a file
    input, an HTMX search box or a hashing step on save that don't belong
    in a compact inline row, so they stay on the child's own full form.

    Args:
        admin (AdminModel[Any]): The child admin configuration.

    Returns:
        list[str]: The editable field names minus upload/autocomplete.
    """
    skip = (
        set(admin.upload_fields)
        | set(admin.autocomplete_fields)
        | set(admin.password_fields)
    )
    return [name for name in admin.editable_field_names() if name not in skip]


def to_display_timezone(value: _dt.datetime, zone: _dt.tzinfo) -> _dt.datetime:
    """Express a stored datetime in the operator's zone.

    A naive value is read as UTC first, because that is what a
    ``TIMESTAMP(timezone=True)`` column stores — and what SQLAlchemy
    hands back naive on SQLite even when the column is declared aware.

    Args:
        value (datetime): The stored value.
        zone (tzinfo): The zone to express it in.

    Returns:
        datetime: An aware datetime in ``zone``, the same instant.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=_dt.UTC)
    return value.astimezone(zone)


def from_display_timezone(value: _dt.datetime, zone: _dt.tzinfo) -> _dt.datetime:
    """Read a datetime the operator typed and return it in UTC.

    A value with no offset is what ``<input type="datetime-local">``
    submits, and it means wall-clock time in ``zone`` — that is the
    whole point of declaring the zone. A value that *does* carry an
    offset already names its instant, so the zone is not applied to it;
    it is only converted.

    Args:
        value (datetime): The submitted value.
        zone (tzinfo): The zone a naive value is read in.

    Returns:
        datetime: An aware datetime in UTC.
    """
    if value.tzinfo is None:
        value = value.replace(tzinfo=zone)
    return value.astimezone(_dt.UTC)


def build_form_fields(
    admin: AdminModel[Any],
    *,
    instance: Any | None = None,
    submitted: Mapping[str, Any] | None = None,
    errors: Mapping[str, str] | None = None,
    fk_options: Mapping[str, list[tuple[str, str]]] | None = None,
    only: Collection[str] | None = None,
    creating: bool = False,
    locale: str = DEFAULT_ADMIN_LOCALE,
) -> list[FormField]:
    """Build the ordered list of form fields for create/edit.

    Args:
        admin (AdminModel[Any]): The admin configuration.
        instance (Any | None): The row being edited (``None`` for
            create), used to pre-fill values.
        submitted (Mapping[str, Any] | None): A rejected submission to
            re-render (takes precedence over ``instance``).
        errors (Mapping[str, str] | None): Per-field error messages.
        fk_options (Mapping[str, list[tuple[str, str]]] | None): For
            foreign-key fields whose target is a registered admin, the
            ``(value, label)`` option pairs — turns the field into a
            select. Resolved by the router (needs a DB query).
        only (Collection[str] | None): Restrict to this subset of field
            names (used by inline formsets); ``None`` keeps all editable
            fields.
        creating (bool): Whether this is the create form, which also takes
            the model's required secret columns
            (:meth:`AdminModel.insertable_secret_names`) as blank inputs.
        locale (str): Language of the error shown on a list the row stores
            and its enum does not cover.

    Returns:
        list[FormField]: Descriptors ready for the template.

    Notes:
        Autocomplete fields get an empty option list on purpose: the router
        fills ``autocomplete_url`` + ``display_label`` and the options are
        fetched on demand over HTMX rather than pre-loaded.

        Upload fields cannot be pre-filled — a browser will not accept a
        value for a file input — so the stored key is surfaced as a
        read-only hint instead, and an existing file never forces the user
        to re-upload to save the form.

        Password fields are never pre-filled either, not even with the
        stored digest, and they are required only on create: an empty box
        on edit means *leave the password alone*, which is the only
        behaviour that lets an operator fix a typo in an e-mail without
        knowing (or resetting) the password.
    """
    columns = sa_inspect(admin.model).columns
    errors = errors or {}
    fk_options = fk_options or {}
    fields: list[FormField] = []
    for name in admin.editable_field_names(creating=creating):
        if only is not None and name not in only:
            continue
        column = columns.get(name)
        if column is None:
            continue
        py = _python_type(column)
        label = admin.label_for(name, locale=locale)
        widget, step, options = _widget_for(column, py)
        is_autocomplete = name in admin.autocomplete_fields
        if is_autocomplete:
            widget = "autocomplete"
            options = []
        elif name in fk_options:
            widget = "select"
            options = list(fk_options[name])
        elif name in admin.choices:
            widget = "select"
            options = list(admin.choices[name])
        is_upload = name in admin.upload_fields
        if is_upload:
            widget = "file"
        is_password = name in admin.password_fields
        if is_password:
            widget = "password"
            label = (
                admin.labels[name] if name in admin.labels else _password_label(name)
            )
        required = not _is_optional(column)
        if is_password:
            required = instance is None and not column.nullable

        value: Any = ""
        checked = False
        error = errors.get(name)
        if is_password:
            value = ""
        elif is_upload:
            current = None if instance is None else getattr(instance, name, None)
            value = current or ""
            if current:
                required = False
        elif submitted is not None:
            if widget == "checkbox":
                checked = _truthy(submitted.get(name))
            else:
                value = submitted.get(name, "")
        elif instance is not None:
            current = getattr(instance, name, None)
            if widget == "checkbox":
                checked = bool(current)
            elif current is None:
                value = ""
            elif widget == "datetime" and isinstance(current, _dt.datetime):
                if admin.display_tzinfo is not None:
                    current = to_display_timezone(current, admin.display_tzinfo)
                value = current.isoformat()[:16]
            elif widget == "date" and isinstance(current, _dt.date):
                value = current.isoformat()[:10]
            elif widget == "time" and isinstance(current, _dt.time):
                value = current.isoformat()[:5]
            elif widget == "json":
                if isinstance(current, UnreadableEnumList) and error is None:
                    error = enum_list_error(current.enum_class, current.reason, locale)
                value = _json.dumps(
                    json_form_value(current), indent=2, default=str, sort_keys=True
                )
            elif isinstance(current, Enum):
                value = str(current.value)
            else:
                value = current

        fields.append(
            FormField(
                name=name,
                label=label,
                widget=widget,
                value=value,
                required=required,
                checked=checked,
                step=step,
                options=options,
                error=error,
                timezone=(admin.display_timezone if widget == "datetime" else None),
                accept=(
                    ",".join(admin.upload_accept[name])
                    if is_upload and name in admin.upload_accept
                    else None
                ),
                accepted_values=(
                    [
                        _json.dumps(member.value, ensure_ascii=False)
                        for member in column.type.enum_class
                    ]
                    if isinstance(column.type, EnumList)
                    else None
                ),
            )
        )
    return fields


def unique_field_names(admin: AdminModel[Any]) -> set[str]:
    """Return the columns a copy of a row may not repeat.

    The primary key, every column declared ``unique=True``, and every
    column of a ``UniqueConstraint`` or unique ``Index`` on the table —
    composite ones included, since copying all of their columns repeats
    the tuple.

    Args:
        admin (AdminModel[Any]): The admin configuration.

    Returns:
        set[str]: The mapped attribute keys of those columns.
    """
    from sqlalchemy import Index, UniqueConstraint

    mapper_columns = sa_inspect(admin.model).columns
    unique: set[Any] = {
        column for column in mapper_columns if column.primary_key or column.unique
    }
    table = getattr(admin.model, "__table__", None)
    if table is not None:
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                unique.update(constraint.columns)
        for index in table.indexes:
            if isinstance(index, Index) and index.unique:
                unique.update(index.columns)
    return {key for key, column in mapper_columns.items() if column in unique}


def duplicate_values(admin: AdminModel[Any], instance: object) -> dict[str, str]:
    """Return the create-form values that copy ``instance``.

    Every column the create form takes, formatted the way the edit form
    shows it, except the ones a copy must not carry: the identity, the
    columns :func:`unique_field_names` returns, upload and password fields,
    the model's secret columns and the audit columns (``created_at``,
    ``updated_at``, ``created_by``, ``updated_by``). Those stay blank.

    Args:
        admin (AdminModel[Any]): The admin configuration.
        instance (object): The row being duplicated.

    Returns:
        dict[str, str]: Field name to the submitted-form value; a checkbox
        is ``"true"`` or ``""``.
    """
    skip = (
        unique_field_names(admin)
        | set(admin.upload_fields)
        | set(admin.password_fields)
        | set(admin.model.get_secret_columns())
        | {admin.identity_field, "id", "created_at", "updated_at"}
        | {"created_by", "updated_by"}
    )
    values: dict[str, str] = {}
    for form_field in build_form_fields(admin, instance=instance, creating=True):
        if form_field.name in skip:
            continue
        if form_field.widget == "checkbox":
            values[form_field.name] = "true" if form_field.checked else ""
        else:
            values[form_field.name] = (
                "" if form_field.value is None else str(form_field.value)
            )
    return values


def _truthy(raw: Any) -> bool:
    """Interpret a posted checkbox value as a boolean.

    Args:
        raw (Any): The submitted value (absent → unchecked).

    Returns:
        bool: ``True`` when the box was checked.
    """
    if raw is None:
        return False
    return str(raw).lower() not in {"", "false", "off", "0", "no"}


def parse_submission(
    admin: AdminModel[Any],
    form: Mapping[str, Any],
    *,
    only: Collection[str] | None = None,
    creating: bool = False,
    locale: str = DEFAULT_ADMIN_LOCALE,
) -> tuple[dict[str, Any], dict[str, str]]:
    """Coerce a posted form into model kwargs + collect field errors.

    Args:
        admin (AdminModel[Any]): The admin configuration.
        form (Mapping[str, Any]): The posted form data.
        only (Collection[str] | None): Restrict parsing to this subset of
            field names (used by inline formsets); ``None`` parses all
            editable fields.
        creating (bool): Whether the submission creates a row, where a blank
            JSON box takes the column default, and which also reads the
            model's required secret columns
            (:meth:`AdminModel.insertable_secret_names`).
        locale (str): Language of the error messages
            (:data:`~tempest_fastapi_sdk.admin.i18n.ADMIN_LOCALES`).

    Returns:
        tuple[dict[str, Any], dict[str, str]]: ``(data, errors)`` where
        ``data`` holds coerced values for the fields that validated and
        ``errors`` maps field name → message for the ones that did not.
        Optional + blank fields are set to ``None`` when nullable, or
        omitted so the column default applies. A blank JSON box is an error
        when an existing row is edited and the column takes no ``NULL``:
        omitting it would keep the old value and still answer success.

    Notes:
        Upload fields are skipped here. They carry an ``UploadFile`` rather
        than a scalar, and the router saves the file and injects the
        resulting key into ``data`` separately.

        Password fields are skipped for the same reason: what the operator
        typed is plaintext and what the column stores is a digest, so
        :func:`parse_password_submission` reads them and
        :func:`apply_password_fields` writes them onto the instance.
    """
    columns = sa_inspect(admin.model).columns
    data: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for name in admin.editable_field_names(creating=creating):
        if only is not None and name not in only:
            continue
        column = columns.get(name)
        if column is None:
            continue
        if name in admin.upload_fields or name in admin.password_fields:
            continue
        py = _python_type(column)
        widget, _step, _options = _widget_for(column, py)

        if widget == "checkbox":
            data[name] = _truthy(form.get(name))
            continue

        raw = form.get(name)
        if isinstance(raw, str):
            raw = raw.strip()
        if raw in (None, ""):
            if widget == "json" and not creating and not column.nullable:
                errors[name] = (
                    admin_text(locale, "form.error.enum_list_blank")
                    if isinstance(column.type, EnumList)
                    else admin_text(locale, "form.error.json_blank")
                )
            elif _is_optional(column):
                if column.nullable:
                    data[name] = None
            else:
                errors[name] = admin_text(locale, "form.error.required")
            continue
        allowed = admin.choices.get(name)
        if allowed is not None and str(raw) not in {value for value, _ in allowed}:
            label = admin.label_for(name, locale=locale)
            errors[name] = admin_text(locale, "form.error.choice", label=label)
            continue
        if widget == "json":
            try:
                parsed = _json.loads(str(raw))
            except (ValueError, TypeError):
                errors[name] = admin_text(
                    locale,
                    "form.error.json",
                    label=admin.label_for(name, locale=locale),
                )
                continue
            if isinstance(column.type, EnumList):
                try:
                    parsed = column.type.to_members(parsed)
                except (UnknownEnumValueError, TypeError) as exc:
                    errors[name] = enum_list_error(column.type.enum_class, exc, locale)
                    continue
            data[name] = parsed
            continue
        try:
            coerced = _coerce_scalar(py, str(raw))
        except (ValueError, TypeError, KeyError):
            errors[name] = admin_text(
                locale,
                "form.error.invalid",
                label=admin.label_for(name, locale=locale),
            )
            continue
        if (
            widget == "datetime"
            and admin.display_tzinfo is not None
            and isinstance(coerced, _dt.datetime)
        ):
            coerced = from_display_timezone(coerced, admin.display_tzinfo)
        data[name] = coerced
    return data, errors


def parse_password_submission(
    admin: AdminModel[Any],
    form: Mapping[str, Any],
    *,
    creating: bool,
    locale: str = DEFAULT_ADMIN_LOCALE,
) -> tuple[dict[str, str], dict[str, str]]:
    """Read the plaintext typed into each password field.

    Kept apart from :func:`parse_submission` because the value never
    reaches the column as typed: what the form carries is plaintext and
    what the column stores is a digest, so the router hashes it onto the
    instance through :func:`apply_password_fields`.

    Blank means two different things by mode, and that asymmetry is the
    whole feature: on create a required column has to be filled, while
    on edit blank means *do not touch the stored hash*.

    Args:
        admin (AdminModel[Any]): The admin configuration.
        form (Mapping[str, Any]): The posted form data.
        creating (bool): Whether this is the create form.
        locale (str): Language of the "required" message; a password
            policy violation keeps the policy's own message.

    Returns:
        tuple[dict[str, str], dict[str, str]]: ``(values, errors)``
        where ``values`` maps field name → plaintext for the fields that
        were filled and validated, and ``errors`` maps field name →
        message for the ones that were not.
    """
    columns = sa_inspect(admin.model).columns
    values: dict[str, str] = {}
    errors: dict[str, str] = {}
    for name in admin.password_fields:
        column = columns.get(name)
        if column is None:
            continue
        raw = form.get(name)
        plain = raw.strip() if isinstance(raw, str) else ""
        if not plain:
            if creating and not column.nullable:
                errors[name] = admin_text(locale, "form.error.required")
            continue
        violation = check_password_policy(plain, admin.password_policy)
        if violation is not None:
            errors[name] = violation.message
            continue
        values[name] = plain
    return values, errors


def apply_password_fields(
    admin: AdminModel[Any],
    instance: object,
    values: Mapping[str, str],
) -> None:
    """Hash each submitted plaintext onto the instance.

    Prefers the model's own ``set_password`` — which is what
    :class:`~tempest_fastapi_sdk.db.BaseUserModel` ships and where a project
    that overrides the hashing algorithm puts it — and falls back to
    :class:`~tempest_fastapi_sdk.utils.PasswordUtils` for a model that declares
    a password column without one.

    Args:
        admin (AdminModel[Any]): The admin configuration.
        instance (object): The row being created or edited.
        values (Mapping[str, str]): ``{field: plaintext}`` from
            :func:`parse_password_submission`.

    Raises:
        ImportError: When the model has no ``set_password`` and the
            ``[auth]`` extra (bcrypt) is not installed.
    """
    if not values:
        return
    setter = getattr(instance, "set_password", None)
    hasher: PasswordUtils | None = None
    for name, plain in values.items():
        if callable(setter) and name == _DEFAULT_PASSWORD_COLUMN:
            setter(plain)
            continue
        if hasher is None:
            hasher = PasswordUtils()
        setattr(instance, name, hasher.hash(plain))


def _coerce_scalar(py: type, raw: str) -> Any:
    """Coerce a non-empty form string to the column's Python type.

    Args:
        py (type): Target Python type.
        raw (str): The submitted string.

    Returns:
        Any: The coerced value.

    Raises:
        ValueError: When the string does not parse for the type.
        KeyError: When an enum value is unknown.
    """
    if isinstance(py, type) and issubclass(py, Enum):
        try:
            return py(raw)
        except ValueError:
            return py(int(raw))
    if py is int:
        return int(raw)
    if py is float:
        return float(raw)
    if py is Decimal:
        return Decimal(raw)
    if py is _dt.datetime:
        return _dt.datetime.fromisoformat(raw)
    if py is _dt.date:
        return _dt.date.fromisoformat(raw)
    if py is _dt.time:
        return _dt.time.fromisoformat(raw)
    if py is _uuid.UUID:
        return _uuid.UUID(raw)
    return raw


def _schema_scalar(annotation: Any) -> Any:
    """Strip ``Optional`` / ``X | None`` from a schema annotation.

    Args:
        annotation (Any): The field's annotation.

    Returns:
        Any: The single non-``None`` member, or the annotation unchanged
        when it is not a two-member union with ``None``.
    """
    if get_origin(annotation) in (Union, _types.UnionType):
        members = [arg for arg in get_args(annotation) if arg is not type(None)]
        if len(members) == 1:
            return members[0]
    return annotation


def _schema_widget(annotation: Any) -> tuple[str, str | None, list[tuple[str, str]]]:
    """Map a schema field type to ``(widget, step, options)``.

    Args:
        annotation (Any): The field annotation, ``Optional`` stripped.

    Returns:
        tuple[str, str | None, list[tuple[str, str]]]: Same shape as the
        column mapping, so ``form.html`` renders both alike.
    """
    if annotation is bool:
        return ("checkbox", None, [])
    if annotation is SecretStr:
        return ("password", None, [])
    if isinstance(annotation, type) and issubclass(annotation, Enum):
        return (
            "select",
            None,
            [(str(member.value), humanize_field(member.name)) for member in annotation],
        )
    if annotation is int:
        return ("number", "1", [])
    if annotation is float or annotation is Decimal:
        return ("number", "any", [])
    if annotation is _dt.datetime:
        return ("datetime", None, [])
    if annotation is _dt.date:
        return ("date", None, [])
    if annotation is _dt.time:
        return ("time", None, [])
    return ("text", None, [])


def schema_form_fields(
    schema: type[PydanticModel],
    *,
    autocomplete: set[str],
    submitted: Any | None = None,
    errors: dict[str, str] | None = None,
) -> list[FormField]:
    """Build the controls of a ``create_handler`` form from its schema.

    Each field becomes one :class:`FormField`: ``title`` (or the name,
    humanized) is the label, the annotation picks the widget, a field
    without a default is required. A field named in ``autocomplete`` is the
    foreign-key search box the column form uses. A ``SecretStr`` is a
    password input and is never echoed back on a re-render.

    Args:
        schema (type[PydanticModel]): The handler's schema.
        autocomplete (set[str]): Field names to render as autocomplete.
        submitted (Any | None): The submitted form, to keep what was typed
            on a re-render; ``None`` pre-fills defaults.
        errors (dict[str, str] | None): Field name to error message.

    Returns:
        list[FormField]: The controls, in schema field order.
    """
    fields: list[FormField] = []
    for name, info in schema.model_fields.items():
        annotation = _schema_scalar(info.annotation)
        widget, step, options = _schema_widget(annotation)
        if name in autocomplete:
            widget = "autocomplete"
        required = info.is_required()
        if submitted is not None:
            raw = submitted.get(name)
            value: Any = "" if raw is None else str(raw)
            checked = widget == "checkbox" and _truthy(raw)
        else:
            default = None if required else info.get_default(call_default_factory=True)
            value = "" if default is None else default
            if isinstance(value, Enum):
                value = value.value
            checked = widget == "checkbox" and bool(default)
        if widget == "password":
            value = ""
        fields.append(
            FormField(
                name=name,
                label=info.title or humanize_field(name),
                widget=widget,
                value=value,
                required=required and widget != "checkbox",
                checked=checked,
                step=step,
                options=options,
                error=(errors or {}).get(name),
            )
        )
    return fields


def parse_schema_submission(
    schema: type[PydanticModel], form: Mapping[str, Any]
) -> tuple[PydanticModel | None, dict[str, str]]:
    """Validate a ``create_handler`` submission against its schema.

    An empty box on an optional field is left out, so the schema's default
    applies instead of ``""``; an unchecked checkbox is ``False``. Every
    other value goes to Pydantic as the string the browser sent, so the
    schema's own coercion and validators decide.

    Args:
        schema (type[PydanticModel]): The handler's schema.
        form (Mapping[str, Any]): The submitted form (``request.form()``).

    Returns:
        tuple[PydanticModel | None, dict[str, str]]: The validated instance
        and no errors, or ``None`` and field name to the first message for
        that field (``"__all__"`` for a model-level error).
    """
    data: dict[str, Any] = {}
    for name, info in schema.model_fields.items():
        annotation = _schema_scalar(info.annotation)
        raw = form.get(name)
        if annotation is bool:
            data[name] = _truthy(raw)
            continue
        if raw is None or (raw == "" and not info.is_required()):
            continue
        data[name] = raw
    try:
        return schema.model_validate(data), {}
    except ValidationError as exc:
        errors: dict[str, str] = {}
        for error in exc.errors():
            location = error.get("loc") or ()
            key = str(location[0]) if location else "__all__"
            errors.setdefault(key, str(error.get("msg", "invalid value")))
        return None, errors


__all__: list[str] = [
    "FormField",
    "build_form_fields",
    "fk_fields",
    "fk_label",
    "from_display_timezone",
    "inline_editable_names",
    "parse_schema_submission",
    "parse_submission",
    "schema_form_fields",
    "to_display_timezone",
]
