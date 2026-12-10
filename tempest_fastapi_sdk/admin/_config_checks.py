"""Construction-time checks :class:`~tempest_fastapi_sdk.admin.config.AdminModel` runs.

The checks live in a private base class so the public module stays under the
repository's file-size ceiling; :class:`AdminModel` inherits them unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Generic

from sqlalchemy.inspection import inspect

from tempest_fastapi_sdk.db.audit import BaseAuditLogModel, audit_redacted_columns
from tempest_fastapi_sdk.db.expressions import resolve_filter_key
from tempest_fastapi_sdk.exceptions.validation import UnknownFilterKeyException

if TYPE_CHECKING:
    pass

from tempest_fastapi_sdk.admin._config_parts import (
    Lens,
    ModelT,
    RelatedCount,
)


class _AdminModelChecks(Generic[ModelT]):
    """Validate the column names an :class:`AdminModel` was configured with.

    Every check reads attributes :meth:`AdminModel.__init__` already set, and
    raises before the admin is registered so a typo fails at import time.

    Attributes:
        model (type[ModelT]): The managed SQLAlchemy model.
        list_display (list[str] | None): Columns shown in the list.
        list_filter (list[str]): Sidebar filter columns.
        search_fields (list[str]): Columns the search box matches.
        readonly_fields (list[str]): Columns locked on the edit form.
        order_key (str | None): Default ordering column.
        identity_field (str): Column that identifies a row.
        can_create (bool): Whether the create form is offered.
        upload_fields (list[str]): File upload columns.
        audit_model (type[BaseAuditLogModel] | None): Audit log model.
        autocomplete_fields (list[str]): Foreign keys with autocomplete.
        lenses (list[Lens]): Saved list views.
        password_fields (list[str]): Columns hashed on write.
        exclude_fields (list[str]): Columns hidden everywhere.
        m2m_fields (list[str]): Many-to-many relationships edited inline.
        related_counts (list[RelatedCount]): Child-row count columns.
    """

    model: type[ModelT]
    list_display: list[str] | None
    list_filter: list[str]
    search_fields: list[str]
    readonly_fields: list[str]
    order_key: str | None
    identity_field: str
    can_create: bool
    upload_fields: list[str]
    audit_model: type[BaseAuditLogModel] | None
    autocomplete_fields: list[str]
    lenses: list[Lens]
    password_fields: list[str]
    exclude_fields: list[str]
    m2m_fields: list[str]
    related_counts: list[RelatedCount]

    def _check_filter_keys(self) -> None:
        """Refuse a filter key the repository would refuse on every request.

        ``list_filter``, ``search_fields`` and every lens' ``filters`` end
        up as keys of the ``filters`` mapping the list view hands to
        :meth:`BaseRepository.paginate`. Since #465 the repository raises
        :class:`~tempest_fastapi_sdk.exceptions.UnknownFilterKeyException` on a key
        the model cannot resolve, so a typo here would turn the list view
        into a 422 the first time an operator opened the tab. Checking at
        construction makes it a boot error naming the option instead.

        The ``start_in`` / ``end_in`` range keys are repository sugar, not
        model attributes, so a lens may carry them unchecked.

        Raises:
            ValueError: When ``list_filter`` or ``search_fields`` names an
                attribute the model has no SQL reading for, or a lens
                carries a key with an unknown column or operator.
        """
        name = self.model.__name__
        for option, fields in (
            ("list_filter", self.list_filter),
            ("search_fields", self.search_fields),
        ):
            unknown: list[str] = []
            for field in fields:
                try:
                    resolve_filter_key(self.model, field)
                except UnknownFilterKeyException:
                    unknown.append(field)
            if unknown:
                raise ValueError(
                    f"AdminModel `{option}` names fields {name} cannot filter "
                    f"on: {', '.join(sorted(unknown))}",
                )
        for lens in self.lenses:
            unknown = []
            for key in lens.filters:
                if key in ("start_in", "end_in"):
                    continue
                try:
                    resolve_filter_key(self.model, key)
                except UnknownFilterKeyException:
                    unknown.append(key)
            if unknown:
                raise ValueError(
                    f"AdminModel lens {lens.name!r} filters on keys {name} "
                    f"cannot resolve: {', '.join(sorted(unknown))}",
                )

    def _check_exclude_fields(self, known: set[str]) -> None:
        """Refuse an ``exclude_fields`` the rest of the config contradicts.

        Args:
            known (set[str]): Every mapped column name on the model.

        Raises:
            ValueError: When a name is not a column, when another option
                also names an excluded column, when ``audit_model`` is set
                and the model's ``__audit_redact__`` omits an excluded
                column, or when ``can_create`` is on and an excluded column
                is ``NOT NULL`` without a default.
        """
        if not self.exclude_fields:
            return
        name = self.model.__name__
        unknown = [field for field in self.exclude_fields if field not in known]
        if unknown:
            raise ValueError(
                f"AdminModel `exclude_fields` names columns {name} does not "
                f"have: {', '.join(sorted(unknown))}",
            )
        excluded = set(self.exclude_fields)
        lens_fields: list[str] = []
        for lens in self.lenses:
            lens_fields.extend(key.split("__", 1)[0] for key in lens.filters)
            if lens.order_by:
                lens_fields.append(lens.order_by.removeprefix("-"))
        named: dict[str, list[str]] = {
            "list_display": self.list_display or [],
            "list_filter": self.list_filter,
            "search_fields": self.search_fields,
            "readonly_fields": self.readonly_fields,
            "upload_fields": self.upload_fields,
            "autocomplete_fields": self.autocomplete_fields,
            "password_fields": self.password_fields,
            "identity_field": [self.identity_field],
            "ordering": [self.order_key] if self.order_key else [],
            "lenses": lens_fields,
        }
        for option, fields in named.items():
            clash = sorted(excluded.intersection(fields))
            if clash:
                raise ValueError(
                    f"AdminModel `exclude_fields` hides {', '.join(clash)}, "
                    f"which `{option}` on {name} also names. Drop it from one "
                    "of the two.",
                )
        if self.audit_model is not None:
            unredacted = sorted(excluded - audit_redacted_columns(self.model))
            if unredacted:
                raise ValueError(
                    f"AdminModel `exclude_fields` hides {', '.join(unredacted)} "
                    f"on a model audited into {self.audit_model.__name__}, which "
                    "would still store the value. List the columns in "
                    f"{name}.__audit_redact__ so the audit records the change "
                    "without it.",
                )
        if not self.can_create:
            return
        columns = inspect(self.model).columns
        required = sorted(
            field
            for field in self.exclude_fields
            if not columns[field].nullable
            and columns[field].default is None
            and columns[field].server_default is None
        )
        if required:
            raise ValueError(
                f"AdminModel `exclude_fields` hides {', '.join(required)}, "
                f"which {name} requires (NOT NULL, no default): the create "
                "form could never fill it. Set can_create=False, or give the "
                "column a default.",
            )

    def _check_m2m_fields(self) -> None:
        """Refuse an ``m2m_fields`` entry that is not a ``secondary`` relationship.

        Raises:
            ValueError: When a name is not a relationship of the model, or
                is one without ``secondary`` (a one-to-many or a
                many-to-one, which the foreign-key widgets already cover).
        """
        relationships = inspect(self.model).relationships
        for name in self.m2m_fields:
            relationship = relationships.get(name)
            if relationship is None or relationship.secondary is None:
                raise ValueError(
                    f"AdminModel `m2m_fields` names {name!r}, which is not a "
                    f"relationship with `secondary` on {self.model.__name__}"
                )

    def _check_related_counts(self) -> None:
        """Refuse a :class:`RelatedCount` whose column does not point here.

        Raises:
            ValueError: When the column's foreign key targets another table,
                or two counts name the same column.
        """
        table = self.model.get_table_name()
        seen: set[str] = set()
        for related in self.related_counts:
            if related.target_table != table:
                raise ValueError(
                    f"RelatedCount {related.model.__name__}.{related.fk_field} "
                    f"references {related.target_table!r}, not {table!r} of "
                    f"{self.model.__name__}"
                )
            if related.key() in seen:
                raise ValueError(
                    f"AdminModel `related_counts` names "
                    f"{related.model.__name__}.{related.fk_field} twice"
                )
            seen.add(related.key())
