"""Declarative configuration objects describing a managed model."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import ColumnElement
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import UnaryExpression

from tempest_fastapi_sdk.admin._config_checks import _AdminModelChecks
from tempest_fastapi_sdk.admin._config_parts import Inline as Inline
from tempest_fastapi_sdk.admin._config_parts import Lens as Lens
from tempest_fastapi_sdk.admin._config_parts import ModelT as ModelT
from tempest_fastapi_sdk.admin._config_parts import RelatedCount as RelatedCount
from tempest_fastapi_sdk.admin._config_parts import (
    _field_key,
    _humanize,
    _normalize_choices,
    _normalize_fields,
    _normalize_ordering,
    _pluralize_name,
)
from tempest_fastapi_sdk.admin.actions import (
    AdminAction,
    AdminCreateHandler,
    AnyActionHandler,
    resolve_admin_action,
)
from tempest_fastapi_sdk.admin.display import default_field_label, humanize_field
from tempest_fastapi_sdk.admin.impersonation import (
    AdminImpersonateAccount,
    AdminImpersonateHandler,
)
from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.db.audit import BaseAuditLogModel
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.repository import BaseRepository
from tempest_fastapi_sdk.utils.password import PasswordPolicy

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.utils.storage_backends import UploadStorage

logger = logging.getLogger(__name__)


FieldRef = InstrumentedAttribute[Any] | str
"""A column reference: either a mapped attribute (``Model.email``) or its
string key (``"email"``). Column references give editor autocomplete and
typo-checking; strings remain accepted for dynamic configuration."""

OrderRef = InstrumentedAttribute[Any] | UnaryExpression[Any] | str
"""An ordering reference: a column (``Model.created_at``, ascending), a
direction-wrapped column (``desc(Model.created_at)``), or a Django-style
string (``"created_at"`` / ``"-created_at"``)."""

EditValidator = Callable[[Any, Mapping[str, Any]], Mapping[str, str]]
"""``(row, posted_form) -> {field: message}``; empty accepts the edit."""

ReadonlyFieldsFor = Callable[[Any], Sequence[FieldRef]]
"""``(row) -> fields``: the columns locked on this row's edit form, on top of
``readonly_fields``."""

AdminRowScope = Callable[
    [Any, "AdminModel[Any]"],
    "ColumnElement[bool] | Awaitable[ColumnElement[bool]]",
]
"""``(principal, admin) -> condition``: the rows of ``admin.model`` the
signed-in principal may reach, as a SQLAlchemy boolean clause. Every row is
``sqlalchemy.true()``, said explicitly; ``None`` (a forgotten ``return``) is
refused with :class:`AdminRowScopeError`. Sync or async."""


class AdminCountStrategyEnum(BaseStrEnum):
    """How the list view counts the rows behind its pagination.

    ``EXACT`` runs ``COUNT(*)`` on every page, as the list always did.
    ``ESTIMATE`` reads PostgreSQL's planner statistic
    (``pg_class.reltuples``) instead, but only while the list shows the
    whole table: with a search, a filter, a lens or a ``row_scope`` clause
    other than ``true()``, the statistic describes rows the operator is not
    looking at, so the count is exact again. Other dialects, and a table
    PostgreSQL never analyzed (``reltuples = -1``), count exactly too.
    ``NONE`` counts nothing: the list shows only previous / next.
    """

    EXACT = "exact"
    ESTIMATE = "estimate"
    NONE = "none"


AdminCountStrategy = AdminCountStrategyEnum | Literal["exact", "estimate", "none"]
"""What ``AdminModel(count_strategy=...)`` takes: the enum or its value."""


class AdminRowScopeError(RuntimeError):
    """A ``row_scope`` returned something that is not a SQLAlchemy clause.

    Raised instead of treating the value as "every row": a scope function
    that forgets its ``return`` hands back ``None``, and reading that as
    unrestricted would open every tenant's rows. The request fails with a
    ``500`` and the error is logged with the model name.
    """


ChoiceSource = type[Enum] | Sequence[str | tuple[str, str]]
"""The fixed values of a ``choices`` field: an ``Enum`` class, or a sequence
of strings or ``(value, label)`` pairs."""


class AdminModel(_AdminModelChecks[ModelT]):
    """Declarative admin configuration for one SQLAlchemy model.

    Instantiate once per managed model and pass it to
    :meth:`AdminSite.register`. Unlike Django's class-based ``ModelAdmin``,
    this is a plain typed instance — the constructor signature is the
    contract, fields accept real SQLAlchemy column attributes (so typos
    surface in the editor, not at runtime), and there is no metaclass
    magic::

        site.register(AdminModel(
            model=UserModel,
            list_display=[UserModel.email, UserModel.is_admin],
            search_fields=[UserModel.email],
            ordering=desc(UserModel.created_at),
        ))

    Args:
        model (type[ModelT]): The SQLAlchemy model class.
        list_display (Sequence[FieldRef] | None): Columns shown in the
            list view. ``None`` defaults to every column except the
            password hash.
        list_filter (Sequence[FieldRef]): Fields surfaced as filter
            dropdowns; matched via the repository's standard filter
            pipeline.
        search_fields (Sequence[FieldRef]): Text columns the list's search
            box (``?q=``) and the export look in. Each word of the term is
            an escaped, case-insensitive ``ILIKE %word%`` ORed across these
            columns, and every word must match in some column; ``%`` and
            ``_`` are literal. The first entry also labels the row in FK
            selects and autocomplete.
        readonly_fields (Sequence[FieldRef]): Fields locked in the detail
            view.
        ordering (OrderRef | None): Default ordering. Accepts a column
            (ascending), ``desc(column)`` / ``asc(column)``, or a string
            column name with an optional leading ``-`` for descending.
            ``None`` falls back to ``created_at`` descending.
        page_size (int): Default rows per page in the list view.
        identity_field (FieldRef): Column used to look up a single row
            from the detail URL. Defaults to ``"id"`` (UUID PK).
        repository_class (type[BaseRepository[Any]] | None): Concrete
            repository. ``None`` synthesizes an anonymous repository bound
            to :attr:`model`.
        verbose_name (str | None): Singular display name; defaults to the
            model name humanized.
        verbose_name_plural (str | None): Plural display name; defaults to
            ``verbose_name`` pluralized (``Category`` -> ``Categories``).
        can_create (bool): Whether the admin exposes the column create
            form + POST endpoint. ``None`` (default) means ``True``, or
            ``False`` when ``create_handler`` is given.
        create_handler (AdminCreateHandler | None): A create flow driven by
            a schema and a service instead of the columns (an API key
            minted and shown once). "+ New" opens the schema's form.
            Mutually exclusive with ``can_create=True``.
        can_edit (bool): Whether the admin exposes the edit form + POST
            endpoint. Default ``True``.
        can_delete (bool): Whether the admin exposes the delete action.
            Default ``True``.
        can_toggle_active (bool): Whether the list view offers the
            built-in "Activate" / "Deactivate" bulk actions (they also need
            ``can_edit``). ``False`` hides them and refuses a forged
            submission — for tables where ``is_active`` carries no meaning,
            such as a payout ledger. Default ``True``.
        can_import (bool): Whether the admin exposes a CSV import page
            (``GET/POST {prefix}/m/{slug}/import``) that bulk-creates
            rows from an uploaded CSV. Default ``False`` (opt-in); also
            requires ``can_create``.
        actions (Sequence[AnyActionHandler]): Custom bulk actions —
            functions decorated with
            :func:`~tempest_fastapi_sdk.admin.admin_action`. Each appears
            in the list view's bulk-action dropdown alongside the built-in
            activate / deactivate / delete; an ``action_policy`` on
            :func:`~tempest_fastapi_sdk.admin.make_admin_router` decides,
            per action, who sees and runs it.
        upload_fields (Sequence[FieldRef]): String columns rendered as
            file inputs in the create/edit form. The uploaded file is
            saved through ``upload_storage`` and the returned storage key
            is written to the column.
        upload_storage (UploadStorage | None): Backend used to persist
            uploaded files (``LocalUploadStorage`` / ``S3UploadStorage``).
            Required when ``upload_fields`` is non-empty.
        upload_accept (Mapping[FieldRef, Sequence[str]] | None): MIME types
            an upload field takes (``{"receipt_key": ["application/pdf"]}``).
            The input gets ``accept=``, and a submission is refused with a
            field error unless the declared type is listed **and**, when the
            list holds any type :func:`~tempest_fastapi_sdk.utils.sniff_mime`
            recognises (:data:`~tempest_fastapi_sdk.utils.SNIFFABLE_MIMETYPES`),
            the leading bytes sniff as a listed type — a PNG renamed ``.pdf``
            is refused. The check is per list, not per type: mixing
            ``text/plain`` with ``application/pdf`` refuses plain text, since
            text has no signature to sniff. A field left out accepts
            anything, as before.
        validate_edit (EditValidator | None): Called on an edit submission
            with the stored row and the posted form, before any upload is
            written; a non-empty ``{field: message}`` refuses the save with
            those errors. The parent's editable inline formset calls it
            too, per existing child row, with that row's posted values.
            For a rule that depends on the row's state, such
            as a receipt that cannot change once the row is final.
        readonly_fields_for (ReadonlyFieldsFor | None): Called with the
            stored row when its edit form is rendered and when it is
            submitted; the columns it returns are locked for that row on
            top of ``readonly_fields``, the same way: left out of the edit
            form, and a value posted for them is ignored on save. For a
            column editable only while the row is in some state, such as a
            reason that freezes once the row is final. It covers the
            columns the form parses — upload and password fields are
            handled apart, so lock those with ``validate_edit`` — and the
            row's own edit form, not an inline formset.
        audit_model (type[BaseAuditLogModel] | None): When set, the detail
            view renders a per-row change timeline read from this audit
            table (matched on ``entity`` = the model name and
            ``entity_id`` = the row id). Pair it with
            ``BaseRepository(audit_model=...)`` +
            ``add_audited`` / ``update_audited`` / ``delete_audited`` so the
            history is actually written. ``None`` (default) shows only the
            ``created_by`` / ``updated_by`` stamps.
        choices (Mapping[FieldRef, ChoiceSource]): Columns rendered as a
            ``<select>`` of fixed values although the column itself is a
            plain ``String`` — an enum stored as text, or an open
            vocabulary the admin should still restrict. Each value is an
            ``Enum`` class (its values, labelled from the member names), a
            sequence of strings, or of ``(value, label)`` pairs. The form
            shows the select and the submission is refused with a field
            error when the value is not in the list. A column that is also
            in ``list_filter`` gets the same select (with the same labels)
            as its list filter instead of a free-text box. A real enum
            column (``Mapped[MyEnum]``) is a select already and needs no
            entry.
        autocomplete_fields (Sequence[FieldRef]): Foreign-key columns
            rendered as a typed search box (HTMX) instead of a
            ``<select>`` of every related row — removing the 1000-row cap
            and the plain-UUID fallback for large target tables. The
            target table must have its own registered ``AdminModel``
            (its ``search_fields`` drive the search).
        inlines (Sequence[Inline]): Related child models listed on this
            model's detail view (Django ``TabularInline`` analog). Each
            :class:`Inline` shows the child rows pointing back via its
            ``fk_field`` plus links to the child admin and an "Add" link
            that pre-fills the parent foreign key.
        lenses (Sequence[Lens]): Named saved list-view presets (Nova-style
            lenses) rendered as tabs above the list; each applies its
            filters + ordering via ``?lens=<slug>``.
        display_timezone (str | None): IANA name of the timezone the
            operator reads and types datetimes in (for example
            ``"America/Sao_Paulo"``). ``None`` — the default — keeps
            every datetime in UTC, which is what the columns store.

            Set it and the panel becomes a real widget instead of a raw
            column editor: the list, the detail view and the edit form
            render each datetime converted to that zone, and a value
            typed into the form is read as wall-clock **there** and
            stored back in UTC. Without it a `TIMESTAMP(timezone=True)`
            column round-trips through an ``<input type="datetime-local">``
            that carries no offset at all, so an operator in Brazil types
            the local hour and the row keeps it as if it were UTC — three
            hours off, with nothing in the page saying which zone the box
            meant.

            Only the human-facing views convert. The CSV/JSON export
            keeps UTC on purpose: it feeds machines, and a timestamp that
            silently changes meaning between the screen and the file is
            worse than one that always means the same thing.
        password_fields (Sequence[FieldRef]): Columns that take a
            plaintext password in the form and store its hash.
        password_policy (PasswordPolicy | None): Policy the plaintext
            must pass. ``None`` uses :class:`PasswordPolicy` defaults.
        exclude_fields (Sequence[FieldRef]): Columns the panel never
            shows or accepts — for a credential that is not a password,
            like a push subscription's ``endpoint`` / ``p256dh`` /
            ``auth``, a device ``push_token`` or a ``totp_secret``.

            ``readonly_fields`` does not cover that case: it locks the
            input and still **prints** the value in the detail view. An
            excluded column leaves every surface at once — list, detail,
            create/edit form, CSV import, CSV/JSON export, sortable
            headers, the parent's inline table and the audit timeline's
            before/after rows — through :meth:`hidden_field_names`.

            Hiding the timeline's rows is not enough on its own: the audit
            table itself would still hold the value. With ``audit_model``
            set, every excluded column must also be listed in the model's
            ``__audit_redact__``, which makes the audit **write**
            :data:`~tempest_fastapi_sdk.db.audit.AUDIT_REDACTED` in its
            place — construction raises otherwise.

            Checked at construction, so a contradiction fails at import
            time instead of rendering the secret anyway: a name that is
            not a column, or one that another option also names
            (``list_display``, ``list_filter``, ``search_fields``,
            ``readonly_fields``, ``upload_fields``,
            ``autocomplete_fields``, ``password_fields``,
            ``identity_field``, ``ordering``, a lens's ``filters`` or
            ``order_by``), raises ``ValueError``. So does excluding a
            ``NOT NULL`` column with no default while ``can_create`` is
            on: the form could never fill it, and every create would end
            in ``Conflict creating <Model>``.
        row_scope (AdminRowScope | None): Called with the signed-in principal and this
            admin on every request that reads or writes a row of :attr:`model`; the
            clause it returns is ANDed into every such query — list, count, export,
            detail, edit, delete, bulk and custom actions, autocomplete and foreign-key
            options where this model is the target, inlines where it is the child,
            upload downloads and the CSV import. Return ``sqlalchemy.true()`` to leave
            the rows unrestricted; any value that is not a SQLAlchemy clause — ``None``
            included — raises :class:`AdminRowScopeError` (fail closed). A row outside
            the clause answers ``404``, the same as a row that does not exist, so the
            response never confirms it is there. A row the principal creates, edits or
            imports must still match the clause after the write, or the write is rolled
            back and refused. For a support role that sees only its own company's rows::

                def own_company(user: UserModel, admin: AdminModel[Any]) -> Any:
                    if user.is_superuser:
                        return true()
                    if user.company_id is None:
                        return false()
                    return TicketModel.company_id == user.company_id

        m2m_fields (Sequence[FieldRef]): Many-to-many relationships
            (``relationship(..., secondary=...)``) edited on the create/edit
            form as a multi-select of the target model's rows. The options
            are the rows the principal reaches through the target admin's
            ``row_scope`` (and need ``VIEW`` on it; without it the field is
            left out and the stored links are kept). Saving replaces the
            whole set in the same transaction as the row; a link the
            operator cannot see is kept, and an id outside the options is
            refused with the "does not exist" error. The detail view lists
            the linked rows. Checked at construction: a name that is not a
            relationship with ``secondary`` raises ``ValueError``.
        related_counts (Sequence[RelatedCount]): Columns of the list view
            counting the child rows that reference each row
            (:class:`RelatedCount`), one ``GROUP BY`` query per page.
        can_duplicate (bool): Show a "Duplicate" button on the detail view
            that opens the create form filled with the row's values, minus
            the identity, unique columns, password and upload fields and the
            audit columns (``created_at``, ``updated_at``, ``created_by``,
            ``updated_by``). Needs the column create form (``can_create``,
            no ``create_handler``) and ``CREATE``; the source row must be in
            the principal's scope. The submission is an ordinary create.
        bulk_edit_fields (Sequence[FieldRef]): Columns the list's selection
            can set on every checked row at once ("Edit field"). The value
            is typed into the column's own widget and validated like the
            edit form; it is written with one ``UPDATE ... WHERE id IN
            (...) AND <scope>`` in a transaction that is rolled back when
            the value takes any row out of the scope. A foreign key is
            checked against the target's scope, and with ``audit_model`` one
            audit entry is written per row. Needs ``can_edit`` and ``EDIT``.
            Each name must be an editable column that is not an upload,
            password or many-to-many field.
        impersonate (AdminImpersonateHandler | None): Turns a row of this
            model into a "log in as" target. The detail view gains a button
            that opens a confirmation page; confirming resolves the account
            (``impersonate_account``), records the attempt, calls
            ``impersonate(operator, account)`` (sync or async) and redirects
            the browser to the URL it returns. Needs
            ``AdminPermissionEnum.IMPERSONATE``, which ``make_admin_router``
            never grants without an ``access_policy``; with one, whatever
            the policy answers for it decides — a deny-list policy ("all but
            ``DELETE``") grants it too. The row must be inside
            ``row_scope``. The impersonation is refused when the row or the
            resolved account is an admin account
            (:meth:`~tempest_fastapi_sdk.admin.AdminAuthBackend.is_admin_account`),
            or when the account's ``id`` loads as an admin principal through
            the backend (a 1:1 profile sharing its primary key with an admin
            user). Each impersonation is logged at ``INFO`` (operator, model,
            row — never the URL) and, with ``audit_model`` set, written there
            as an ``event`` entry **before** the handler runs. See
            :func:`~tempest_fastapi_sdk.admin.make_jwt_impersonation_handler`.
        impersonate_account (AdminImpersonateAccount | None): Maps the row
            to the account the handler enters as (``lambda profile:
            profile.user``), sync or async; ``None`` (default) is the row
            itself. The admin-account refusal runs on what it returns, and
            the handler receives it as its second argument. Returning
            ``None`` answers ``404``.
        count_strategy (AdminCountStrategy): How the list counts its rows:
            ``"exact"`` (default), ``"estimate"`` or ``"none"``. See
            :class:`AdminCountStrategyEnum`. The dashboard card of the model
            follows the same strategy.

    Raises:
        TypeError: When ``model`` is not a subclass of :class:`BaseModel`,
            or when a field reference cannot be resolved to a column key.
        ValueError: When ``display_timezone`` is not a zone the host's
            tz database knows, or when ``list_filter``, ``search_fields`` or
            a lens' ``filters`` carries a key the repository would refuse
            with ``UnknownFilterKeyException`` (unknown column or operator),
            or when ``create_handler`` is combined with ``can_create=True``,
            or when ``count_strategy`` is not an :class:`AdminCountStrategyEnum`
            value.
    """

    def __init__(
        self,
        model: type[ModelT],
        *,
        list_display: Sequence[FieldRef] | None = None,
        list_filter: Sequence[FieldRef] = (),
        search_fields: Sequence[FieldRef] = (),
        readonly_fields: Sequence[FieldRef] = (),
        ordering: OrderRef | None = None,
        page_size: int = 25,
        identity_field: FieldRef = "id",
        repository_class: type[BaseRepository[Any]] | None = None,
        verbose_name: str | None = None,
        verbose_name_plural: str | None = None,
        can_create: bool | None = None,
        can_edit: bool = True,
        can_delete: bool = True,
        can_import: bool = False,
        can_toggle_active: bool = True,
        actions: Sequence[AnyActionHandler] = (),
        upload_fields: Sequence[FieldRef] = (),
        upload_storage: UploadStorage | None = None,
        audit_model: type[BaseAuditLogModel] | None = None,
        autocomplete_fields: Sequence[FieldRef] = (),
        inlines: Sequence[Inline] = (),
        lenses: Sequence[Lens] = (),
        display_timezone: str | None = None,
        password_fields: Sequence[FieldRef] = (),
        password_policy: PasswordPolicy | None = None,
        exclude_fields: Sequence[FieldRef] = (),
        create_handler: AdminCreateHandler | None = None,
        choices: Mapping[FieldRef, ChoiceSource] | None = None,
        labels: Mapping[FieldRef, str] | None = None,
        upload_accept: Mapping[FieldRef, Sequence[str]] | None = None,
        validate_edit: EditValidator | None = None,
        readonly_fields_for: ReadonlyFieldsFor | None = None,
        row_scope: AdminRowScope | None = None,
        m2m_fields: Sequence[FieldRef] = (),
        related_counts: Sequence[RelatedCount] = (),
        can_duplicate: bool = False,
        bulk_edit_fields: Sequence[FieldRef] = (),
        impersonate: AdminImpersonateHandler | None = None,
        impersonate_account: AdminImpersonateAccount | None = None,
        count_strategy: AdminCountStrategy = AdminCountStrategyEnum.EXACT,
    ) -> None:
        """Build and validate the configuration. See class docstring."""
        if not isinstance(model, type) or not issubclass(model, BaseModel):
            raise TypeError("AdminModel `model` must be a subclass of BaseModel")

        self.model: type[ModelT] = model
        self.list_display: list[str] | None = (
            None if list_display is None else _normalize_fields(list_display)
        )
        self.list_filter: list[str] = _normalize_fields(list_filter)
        self.search_fields: list[str] = _normalize_fields(search_fields)
        self.readonly_fields: list[str] = _normalize_fields(readonly_fields)
        self.order_key: str | None
        self.order_ascending: bool
        self.order_key, self.order_ascending = _normalize_ordering(ordering)
        self.page_size: int = page_size
        self.identity_field: str = _field_key(identity_field)
        self.repository_class: type[BaseRepository[Any]] | None = repository_class
        self.verbose_name: str | None = verbose_name
        self.verbose_name_plural: str | None = verbose_name_plural
        if create_handler is not None and can_create:
            raise ValueError(
                f"AdminModel for {model.__name__}: `create_handler` replaces the "
                "column form, so it cannot be combined with can_create=True. "
                "Drop can_create; the '+ New' button opens the handler's form."
            )
        self.create_handler: AdminCreateHandler | None = create_handler
        self.can_create: bool = (
            create_handler is None if can_create is None else can_create
        )
        self.can_edit: bool = can_edit
        self.can_delete: bool = can_delete
        self.can_import: bool = can_import
        self.can_toggle_active: bool = can_toggle_active
        self._actions: dict[str, AdminAction] = {}
        for func in actions:
            action = resolve_admin_action(func)
            if action.name in self._actions:
                raise ValueError(
                    f"Duplicate admin action name {action.name!r} on {model.__name__}",
                )
            self._actions[action.name] = action
        self.upload_fields: list[str] = _normalize_fields(upload_fields)
        self.upload_storage: UploadStorage | None = upload_storage
        if self.upload_fields and self.upload_storage is None:
            raise ValueError(
                "AdminModel `upload_fields` requires an `upload_storage` "
                "(e.g. LocalUploadStorage / S3UploadStorage).",
            )
        self.upload_accept: dict[str, list[str]] = {
            _field_key(ref): list(types) for ref, types in (upload_accept or {}).items()
        }
        stray = sorted(set(self.upload_accept) - set(self.upload_fields))
        if stray:
            raise ValueError(
                f"AdminModel `upload_accept` names fields that are not "
                f"`upload_fields`: {', '.join(stray)}",
            )
        self.validate_edit: EditValidator | None = validate_edit
        self.readonly_fields_for: ReadonlyFieldsFor | None = readonly_fields_for
        self.row_scope: AdminRowScope | None = row_scope
        self.impersonate: AdminImpersonateHandler | None = impersonate
        self.impersonate_account: AdminImpersonateAccount | None = impersonate_account
        try:
            self.count_strategy: AdminCountStrategyEnum = AdminCountStrategyEnum(
                count_strategy
            )
        except ValueError as exc:
            raise ValueError(
                f"AdminModel `count_strategy` {count_strategy!r} is not one of "
                f"{', '.join(member.value for member in AdminCountStrategyEnum)}",
            ) from exc
        if audit_model is not None and (
            not isinstance(audit_model, type)
            or not issubclass(audit_model, BaseAuditLogModel)
        ):
            raise TypeError(
                "AdminModel `audit_model` must be a subclass of BaseAuditLogModel",
            )
        self.audit_model: type[BaseAuditLogModel] | None = audit_model
        self.autocomplete_fields: list[str] = _normalize_fields(autocomplete_fields)
        self.choices: dict[str, list[tuple[str, str]]] = _normalize_choices(
            self.model, choices or {}
        )
        self.labels: dict[str, str] = {
            _field_key(ref): str(text) for ref, text in (labels or {}).items()
        }
        self.inlines: list[Inline] = list(inlines)
        self.lenses: list[Lens] = list(lenses)
        self.password_fields: list[str] = _normalize_fields(password_fields)
        self.password_policy: PasswordPolicy = password_policy or PasswordPolicy()
        known = set(self.column_names())
        unknown = [name for name in self.password_fields if name not in known]
        if unknown:
            raise ValueError(
                f"AdminModel `password_fields` names columns {model.__name__} "
                f"does not have: {', '.join(sorted(unknown))}",
            )
        if self.password_fields and self.can_import:
            raise ValueError(
                "AdminModel cannot combine `password_fields` with "
                "`can_import=True`: hashing a plaintext column read from a "
                "file is a separate decision, and the importer would post "
                "rows with no password at all. Import without the password "
                "column and set it per row, or set can_import=False.",
            )
        self._check_filter_keys()
        self.exclude_fields: list[str] = _normalize_fields(exclude_fields)
        self._check_exclude_fields(known)
        self.m2m_fields: list[str] = _normalize_fields(m2m_fields)
        self._check_m2m_fields()
        self.related_counts: list[RelatedCount] = list(related_counts)
        self._check_related_counts()
        if can_duplicate and not self.can_create:
            raise ValueError(
                f"AdminModel for {model.__name__}: `can_duplicate` opens the "
                "column create form, so it needs can_create=True and no "
                "create_handler."
            )
        self.can_duplicate: bool = can_duplicate
        self.bulk_edit_fields: list[str] = _normalize_fields(bulk_edit_fields)
        self._check_bulk_edit_fields()
        self.display_timezone: str | None = display_timezone
        self.display_tzinfo: ZoneInfo | None = None
        if display_timezone is not None:
            try:
                self.display_tzinfo = ZoneInfo(display_timezone)
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise ValueError(
                    f"AdminModel `display_timezone` {display_timezone!r} is not "
                    "a zone this host's tz database knows",
                ) from exc

    def _check_bulk_edit_fields(self) -> None:
        """Refuse a ``bulk_edit_fields`` entry the edit form would not take.

        Raises:
            ValueError: When ``can_edit`` is off, or a name is not an
                editable column, or is an upload or password field.
        """
        if not self.bulk_edit_fields:
            return
        name = self.model.__name__
        if not self.can_edit:
            raise ValueError(
                f"AdminModel for {name}: `bulk_edit_fields` needs can_edit=True"
            )
        editable = set(self.editable_field_names())
        refused = sorted(
            field
            for field in self.bulk_edit_fields
            if field not in editable
            or field in self.upload_fields
            or field in self.password_fields
        )
        if refused:
            raise ValueError(
                f"AdminModel `bulk_edit_fields` names {', '.join(refused)}, which "
                f"{name}'s edit form does not take as a plain column (not "
                "editable, an upload or a password field)"
            )

    def get_lens(self, slug: str) -> Lens | None:
        """Return the registered lens whose slug matches, or ``None``.

        Args:
            slug (str): The ``?lens=`` value.

        Returns:
            Lens | None: The matching lens.
        """
        for lens in self.lenses:
            if lens.slug() == slug:
                return lens
        return None

    async def scope_for(self, principal: object) -> ColumnElement[bool] | None:
        """Resolve :attr:`row_scope` for ``principal``.

        Args:
            principal (object): The signed-in admin principal.

        Returns:
            ColumnElement[bool] | None: The clause the principal's rows must
            match, or ``None`` when the admin declares no ``row_scope``.

        Raises:
            AdminRowScopeError: When the scope returns (or awaits to)
                anything that is not a SQLAlchemy clause, ``None`` included;
                logged with the model name before it propagates.
        """
        if self.row_scope is None:
            return None
        result: Any = self.row_scope(principal, self)
        if not isinstance(result, ColumnElement) and isinstance(result, Awaitable):
            result = await result
        if not isinstance(result, ColumnElement):
            logger.error(
                "AdminModel(%s).row_scope returned %r instead of a SQLAlchemy "
                "clause; refusing the request (return sqlalchemy.true() for "
                "every row)",
                self.model.__name__,
                result,
            )
            raise AdminRowScopeError(
                f"row_scope of {self.model.__name__} returned {type(result).__name__}, "
                "not a SQLAlchemy clause; return sqlalchemy.true() for every row"
            )
        return cast("ColumnElement[bool]", result)

    @property
    def creates(self) -> bool:
        """Whether the list shows "+ New": the column form or a handler.

        Returns:
            bool: ``True`` when :attr:`can_create` or :attr:`create_handler`
            is set.
        """
        return self.can_create or self.create_handler is not None

    def get_verbose_name(self) -> str:
        """Return the configured (or auto-derived) singular display name.

        Returns:
            str: The display name.
        """
        if self.verbose_name:
            return self.verbose_name
        return _humanize(self.model.__name__.removesuffix("Model"))

    def get_verbose_name_plural(self) -> str:
        """Return the configured (or auto-derived) plural display name.

        Returns:
            str: The plural display name.
        """
        if self.verbose_name_plural:
            return self.verbose_name_plural
        return _pluralize_name(self.get_verbose_name())

    def label_for(self, field: FieldRef, *, locale: str | None = None) -> str:
        """Return the display label for ``field`` on this model.

        Checks :attr:`labels` first, then localized defaults for common
        columns (``created_at``, ``updated_at``, ``is_active``, ``id``), and
        finally :func:`humanize_field`.

        Args:
            field (FieldRef): Column name or ORM attribute.
            locale (str | None): Active admin locale, when known.

        Returns:
            str: Operator-facing field label.
        """
        name = _field_key(field)
        explicit = self.labels.get(name)
        if explicit is not None:
            return explicit
        return default_field_label(name, locale)

    def choice_label(self, field: FieldRef, value: object) -> str | None:
        """Return the configured ``choices`` label for ``value``, if any.

        Args:
            field (FieldRef): Column name or ORM attribute.
            value (object): Cell value (``Enum``, list of ``Enum``, or scalar).

        Returns:
            str | None: Display text from :attr:`choices`, or ``None`` when
            the field has no matching choice label.
        """
        name = _field_key(field)
        options = self.choices.get(name)
        if not options:
            return None
        lookup = dict(options)
        if isinstance(value, Enum):
            return lookup.get(str(value.value))
        if isinstance(value, list):
            if not value:
                return None
            parts: list[str] = []
            matched = False
            for item in value:
                raw = str(item.value) if isinstance(item, Enum) else str(item)
                if raw in lookup:
                    parts.append(lookup[raw])
                    matched = True
                elif isinstance(item, Enum):
                    parts.append(humanize_field(str(item.name)))
                else:
                    parts.append(raw)
            return ", ".join(parts) if matched else None
        if value is None:
            return None
        return lookup.get(str(value))

    def get_slug(self) -> str:
        """Return the URL slug under which the model is exposed.

        The model's :meth:`~tempest_fastapi_sdk.BaseModel.get_table_name`,
        so admin URLs and DB tables stay in sync.

        Returns:
            str: The slug.
        """
        return self.model.get_table_name()

    def column_names(self) -> list[str]:
        """Return every mapped column name on :attr:`model`.

        Returns:
            list[str]: Column keys in declaration order.
        """
        return [attr.key for attr in inspect(self.model).mapper.column_attrs]

    def hidden_field_names(self) -> set[str]:
        """Return the columns no read surface of the panel may show.

        ``hashed_password``, every credential column the model declares
        in ``__secret_columns__`` (the SDK's own ``MFAMixin.totp_secret``,
        the push subscription and device-token keys, the refresh-token
        and recovery-code digests — see
        :meth:`~tempest_fastapi_sdk.db.model.BaseModel.get_secret_columns`),
        every ``password_fields`` column and every ``exclude_fields``
        column. The list, the export, the detail view, the sortable
        headers, a parent's inline table and the audit timeline all filter
        through this one set, so hiding a column is one decision and not
        one per template.

        Returns:
            set[str]: The hidden column names.
        """
        return {
            "hashed_password",
            *self.model.get_secret_columns(),
            *self.password_fields,
            *self.exclude_fields,
        }

    def resolved_list_display(self) -> list[str]:
        """Return the effective ``list_display`` column list.

        Defaults to every column except :meth:`hidden_field_names` when
        unconfigured. A column named in ``password_fields`` is dropped
        even from an explicit ``list_display`` — this list also feeds the
        CSV/JSON export, and a digest has no business in either.

        Returns:
            list[str]: The list of columns to render.
        """
        hidden = self.hidden_field_names()
        if self.list_display is not None:
            return [name for name in self.list_display if name not in hidden]
        return [name for name in self.column_names() if name not in hidden]

    def readonly_field_names_for(self, instance: ModelT) -> set[str]:
        """Return the columns locked on one row's edit form.

        Args:
            instance (ModelT): The stored row.

        Returns:
            set[str]: ``readonly_fields`` and the model's
            ``__readonly_columns__``, plus what ``readonly_fields_for``
            returns for ``instance``.
        """
        names = {*self.readonly_fields, *self.model.get_readonly_columns()}
        if self.readonly_fields_for is not None:
            names |= set(_normalize_fields(self.readonly_fields_for(instance)))
        return names

    def editable_field_names(
        self, *, creating: bool = False, instance: ModelT | None = None
    ) -> list[str]:
        """Return the columns a create/edit form should expose.

        Excludes the primary key, the audit timestamps
        (``created_at`` / ``updated_at``), the password hash, the
        model's ``__secret_columns__`` and ``__readonly_columns__``, and any
        column listed in ``readonly_fields`` or ``exclude_fields`` — none of
        which a user edits directly through the generic admin form.

        A secret column that is ``NOT NULL`` with no default comes back
        when ``creating``: the create form starts blank, so it shows no
        stored value, and without the input no row of a model like
        ``BaseWebPushSubscriptionModel`` could be created through the
        panel. The edit form, the inline formset and every read surface
        still leave it out, since those would print the stored value.

        A column named in ``password_fields`` is the exception: it comes
        back in, rendered as a password box that takes plaintext and is
        hashed on save. Without it no ``BaseUserModel`` subclass could
        be created through the panel at all — the form omitted the
        column, the insert hit the ``NOT NULL`` and the operator read
        ``Conflict creating <Model>``.

        Args:
            creating (bool): Whether the form is the create form, which
                takes the required secret columns as blank inputs.
            instance (Any | None): The row being edited; when given, the
                columns ``readonly_fields_for`` locks for it are left out
                too (:meth:`readonly_field_names_for`).

        Returns:
            list[str]: Editable column keys in declaration order.
        """
        secrets = set(self.model.get_secret_columns())
        if creating:
            secrets -= self.insertable_secret_names()
        locked = (
            self.readonly_field_names_for(instance)
            if instance is not None
            else {*self.readonly_fields, *self.model.get_readonly_columns()}
        )
        skip = (
            (
                locked
                | {
                    "id",
                    "created_at",
                    "updated_at",
                    "hashed_password",
                }
                | secrets
            )
            - set(self.password_fields)
        ) | set(self.exclude_fields)
        return [name for name in self.column_names() if name not in skip]

    def insertable_secret_names(self) -> set[str]:
        """Return the secret columns the create form must still accept.

        The ``__secret_columns__`` that are ``NOT NULL`` with neither a
        default nor a server default and that ``exclude_fields`` does not
        already remove: an insert without them could only fail. They are
        write-only — rendered blank on the create form and never read back
        by any surface.

        Returns:
            set[str]: The required secret column names.
        """
        columns = inspect(self.model).columns
        excluded = set(self.exclude_fields)
        return {
            name
            for name in self.model.get_secret_columns()
            if name in columns
            and name not in excluded
            and not columns[name].nullable
            and columns[name].default is None
            and columns[name].server_default is None
        }

    def build_repository(self, session: AsyncSession) -> BaseRepository[ModelT]:
        """Instantiate the repository for ``session``.

        Uses :attr:`repository_class` when provided (typically a subclass
        adding custom queries), otherwise instantiates :class:`BaseRepository`
        directly with ``model=self.model``.

        Args:
            session (AsyncSession): The DB session to bind.

        Returns:
            BaseRepository[ModelT]: A repository ready to use.
        """
        if self.repository_class is not None:
            factory = cast(
                "Callable[[AsyncSession], BaseRepository[ModelT]]",
                self.repository_class,
            )
            return factory(session)
        return BaseRepository(session, model=self.model)

    def custom_actions(self) -> list[AdminAction]:
        """Return the registered custom actions in declaration order.

        Returns:
            list[AdminAction]: The actions passed via ``actions=`` (``[]``
            when none were registered).
        """
        return list(self._actions.values())

    def get_action(self, name: str) -> AdminAction | None:
        """Return the custom action named ``name``, or ``None``.

        Args:
            name (str): The action identifier (its submitted form value).

        Returns:
            AdminAction | None: The matching action, or ``None`` when no
            custom action with that name is registered.
        """
        return self._actions.get(name)


__all__: list[str] = [
    "AdminModel",
    "AdminRowScope",
    "AdminRowScopeError",
    "ChoiceSource",
    "EditValidator",
    "FieldRef",
    "Inline",
    "Lens",
    "OrderRef",
    "ReadonlyFieldsFor",
    "RelatedCount",
]
