"""Row-scope, foreign-key and filter helpers of the admin router context.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, TypeVar, cast

from fastapi import (
    Request,
)
from sqlalchemy import event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import update as sa_update

from tempest_fastapi_sdk.admin._delete_refusal import refusing_referenced
from tempest_fastapi_sdk.admin._router_base import (
    FK_OPTION_CAP,
    logger,
)
from tempest_fastapi_sdk.admin._router_context import AdminRouterContextBase
from tempest_fastapi_sdk.admin._router_queries import (
    _CommittedOutOfScopeError,
    _date_shortcut_ranges,
    _date_shortcut_url,
    _enum_filter_options,
    _filter_kind,
    _filter_python_type,
    _identity_value,
    _RowOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_views import FilterSpec
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.forms import (
    fk_fields,
    fk_label,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.db.signals import RepositorySignalEnum, emit, has_handlers
from tempest_fastapi_sdk.db.transaction import transaction

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement
    from sqlalchemy.engine import CursorResult
    from sqlalchemy.ext.asyncio import AsyncSession


ResultT = TypeVar("ResultT")
"""What the write a scope check wraps returns, handed back unchanged."""

RowT = TypeVar("RowT", bound=BaseModel)
"""The row a scoped write saved, handed back unchanged."""


class AdminRouterScopeContext(AdminRouterContextBase[PrincipalT]):
    """Row-scope, foreign-key and filter helpers of the admin router context."""

    async def get_scoped(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        identity: str,
    ) -> BaseModel | None:
        """Load one row by its URL identity, inside the principal's scope.

        Args:
            admin (AdminModel[Any]): The admin the row belongs to.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            identity (str): The identity segment from the URL.

        Returns:
            BaseModel | None: The row, or ``None`` when it does not exist **or**
            falls outside :meth:`AdminModel.scope_for`; callers answer
            ``404`` for both, so the response never tells them apart.
        """
        value = _identity_value(getattr(admin.model, admin.identity_field), identity)
        if value is None:
            return None
        return await admin.build_repository(db_session).get_or_none(
            {admin.identity_field: value},
            where=await admin.scope_for(principal),
        )

    async def write_in_scope(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        write: Callable[[], Awaitable[RowT]],
    ) -> RowT:
        """Run a row write and refuse it when the row leaves the scope.

        With no scope the write runs as before, committing on its own.
        With one, it runs inside :func:`~tempest_fastapi_sdk.db.transaction`
        so the repository only flushes; the written row is then counted
        against the clause in the same transaction, and a row that no
        longer matches raises, which rolls the write back before anything
        is committed. That is what keeps an operator from creating a row
        for another tenant, or editing one of theirs into it.

        Args:
            admin (AdminModel[Any]): The admin the row belongs to.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            write (Callable[[], Awaitable[RowT]]): Performs the write and
                returns the written row.

        Returns:
            RowT: What ``write`` returned.

        Raises:
            _RowOutOfScopeError: When the written row falls outside the
                scope; nothing was committed.
        """
        scope = await admin.scope_for(principal)
        if scope is None:
            return await write()
        async with transaction(db_session):
            saved = await write()
            matches = await admin.build_repository(db_session).count(
                {"id": saved.id}, where=scope
            )
            if not matches:
                raise _RowOutOfScopeError
        return saved

    async def delete_scoped(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        instance: BaseModel,
    ) -> bool:
        """Delete one row with the scope inside the ``DELETE`` statement.

        Without a scope this is the repository's ``delete``. With one, the
        statement is ``DELETE ... WHERE id = :id AND <scope>``, so a row
        that left the scope between the lookup and the delete is not
        removed; ``PRE_DELETE`` / ``POST_DELETE`` handlers still run around
        it, as :meth:`BaseRepository.delete` runs them. When the statement
        deletes nothing, the block is rolled back — whatever a
        ``PRE_DELETE`` handler wrote in the session is undone — and no
        ``POST_DELETE`` fires. The instance is expunged before the commit,
        as the repository does, so a ``POST_DELETE`` handler still reads
        its columns under ``expire_on_commit=True``.

        Args:
            admin (AdminModel[Any]): The row's admin.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            instance (BaseModel): The row, already loaded inside the scope.

        Returns:
            bool: Whether a row was deleted.

        Raises:
            _DeleteRefusedError: When another row still references this one,
                or the repository refuses with a ``409``. Rolled back.
        """
        repository = admin.build_repository(db_session)
        scope = await admin.scope_for(principal)
        if scope is None:
            async with refusing_referenced(db_session, admin.model):
                await repository.delete(instance.id)
            return True
        signals = has_handlers(
            admin.model, RepositorySignalEnum.PRE_DELETE
        ) or has_handlers(admin.model, RepositorySignalEnum.POST_DELETE)
        try:
            async with (
                refusing_referenced(db_session, admin.model),
                transaction(db_session),
            ):
                if signals:
                    await emit(
                        type(instance), RepositorySignalEnum.PRE_DELETE, instance
                    )
                deleted = await repository.delete_many({"id": instance.id}, where=scope)
                if not deleted:
                    raise _RowOutOfScopeError
                if instance in db_session:
                    db_session.expunge(instance)
        except _RowOutOfScopeError:
            return False
        if signals:
            await emit(type(instance), RepositorySignalEnum.POST_DELETE, instance)
        return True

    async def toggle_in_scope(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        ids: list[Any],
        scope: ColumnElement[bool],
        *,
        active: bool,
    ) -> bool:
        """Activate or deactivate rows with the scope in the ``UPDATE``.

        Follows the edit form's rule: when the new ``is_active`` takes any
        of the rows out of the scope (a scope that filters on it), the
        whole statement is rolled back.

        Args:
            admin (AdminModel[Any]): The rows' admin.
            db_session (AsyncSession): The DB session.
            ids (list[Any]): The selected, reachable ids.
            scope (ColumnElement[bool]): The principal's scope.
            active (bool): The new ``is_active``.

        Returns:
            bool: ``True`` when committed, ``False`` when refused.
        """
        try:
            async with transaction(db_session):
                result = await db_session.execute(
                    sa_update(admin.model)
                    .where(admin.model.id.in_(ids), scope)
                    .values(is_active=active)
                    .execution_options(synchronize_session=False)
                )
                touched = cast("CursorResult[Any]", result).rowcount or 0
                still = await admin.build_repository(db_session).count(
                    {"id": ids}, where=scope
                )
                if still < touched:
                    raise _RowOutOfScopeError
        except _RowOutOfScopeError:
            return False
        return True

    async def inserts_in_scope(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        run: Callable[[], Awaitable[ResultT]],
    ) -> ResultT:
        """Run a ``create_handler`` and check every row of the model it wrote.

        The handler writes through a service and returns no row. With a
        scope, ``run`` executes inside
        :func:`~tempest_fastapi_sdk.db.transaction`; every instance of
        :attr:`AdminModel.model` the session flushes as new **or changed**
        (collected on ``before_flush`` from ``session.new`` and
        ``session.dirty``, so an upsert that edits an existing row counts
        too) is counted against the scope in the same transaction before
        it commits, and one outside it raises and rolls everything back.

        Escapes the check: rows written through Core (``insert()``,
        ``update()``, ``bulk_create_values``), a service that opens a
        session of its own, and rows of **other** models the handler
        writes. A handler that commits the session itself has already
        made its rows durable: the check still runs, and a row outside the
        scope raises :class:`_CommittedOutOfScopeError` (logged at
        ``ERROR``) instead of claiming nothing was saved.

        Args:
            admin (AdminModel[Any]): The admin the handler creates rows of.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            run (Callable[[], Awaitable[ResultT]]): The write.

        Returns:
            ResultT: What ``run`` returned.

        Raises:
            _RowOutOfScopeError: When a written row falls outside the scope;
                nothing was committed.
            _CommittedOutOfScopeError: The same, after the handler committed
                the rows itself.
        """
        scope = await admin.scope_for(principal)
        if scope is None:
            return await run()
        written: list[Any] = []
        commits: list[bool] = []

        def _collect(session: Any, _context: Any, _instances: Any) -> None:
            """Remember the rows of the admin's model about to be flushed.

            Args:
                session (Any): The sync session.
                _context (Any): The flush context (unused).
                _instances (Any): Deprecated argument (unused).
            """
            written.extend(
                instance
                for instance in (*session.new, *session.dirty)
                if isinstance(instance, admin.model)
            )

        def _committed(_session: Any) -> None:
            """Note that the session committed while the handler ran.

            Args:
                _session (Any): The sync session (unused).
            """
            commits.append(True)

        sync_session = db_session.sync_session
        event.listen(sync_session, "before_flush", _collect)
        event.listen(sync_session, "after_commit", _committed)
        try:
            async with transaction(db_session):
                result = await run()
                await db_session.flush()
                handler_committed = bool(commits)
                ids = {row.id for row in written}
                if ids:
                    reachable = await admin.build_repository(db_session).count(
                        {"id": list(ids)}, where=scope
                    )
                    if reachable != len(ids):
                        if handler_committed:
                            logger.error(
                                "create_handler of %s committed a row outside "
                                "the principal's row_scope; it could not be "
                                "rolled back",
                                admin.get_slug(),
                            )
                            raise _CommittedOutOfScopeError
                        raise _RowOutOfScopeError
        finally:
            event.remove(sync_session, "before_flush", _collect)
            event.remove(sync_session, "after_commit", _committed)
        return result

    async def fk_scope_errors(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        data: dict[str, Any],
        *,
        current: Any | None = None,
    ) -> dict[str, str]:
        """Refuse foreign-key values that point outside the target's scope.

        Only a foreign key whose target table has a registered admin with a
        ``row_scope`` is checked: its value must name a row the principal
        reaches there. A row outside the scope gets the same field error as
        one that does not exist, so a forged ``POST`` learns nothing about
        other tenants' ids. A value equal to what ``current`` already holds
        is not checked, so an edit keeps a reference it cannot see instead
        of failing on it. A ``create_handler`` form goes through the same
        check for each schema field named like a foreign-key column.

        Every foreign-key column of the model whose name is a key of
        ``data`` is checked — not only the editable ones. A
        ``create_handler`` schema accepts fields regardless of
        ``readonly_fields`` and ``exclude_fields``, and selecting the
        columns from ``fk_fields`` (editable only) let a locked
        ``category_id`` point at another tenant's row. The column form's
        ``data`` comes from ``parse_submission``, which reads only
        editable names, so that path checks the same columns as before.

        The column is matched to its first ``ForeignKey``: a column in a
        composite ``ForeignKeyConstraint``, or one carrying several
        foreign keys, is checked against that one target column alone.

        Args:
            admin (AdminModel[Any]): The admin being written.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            data (dict[str, Any]): The parsed values about to be written.
            current (Any | None): The stored row, on an edit.

        Returns:
            dict[str, str]: Field → error for each refused value.
        """
        _t = self.t
        site = self.site
        errors: dict[str, str] = {}
        columns = sa_inspect(admin.model).columns
        for field_name, column in columns.items():
            if field_name not in data or not column.foreign_keys:
                continue
            value = data.get(field_name)
            if value is None:
                continue
            table = next(iter(column.foreign_keys)).column.table.name
            if current is not None and getattr(current, field_name, None) == value:
                continue
            referenced = site.get(table)
            if referenced is None or referenced.row_scope is None:
                continue
            target = next(iter(columns[field_name].foreign_keys)).column.name
            lookup = (
                _identity_value(getattr(referenced.model, target, None), value)
                if isinstance(value, str)
                else value
            )
            found = lookup is not None and await referenced.build_repository(
                db_session
            ).count({target: lookup}, where=await referenced.scope_for(principal))
            if not found:
                errors[field_name] = _t("form.error.fk_missing")
        return errors

    async def resolve_fk_options(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
    ) -> dict[str, list[tuple[str, str]]]:
        """Build select options for FK fields whose target is registered.

        A foreign key whose referenced table has its own
        :class:`AdminModel` becomes a dropdown of related rows
        (Django's FK select). FKs to unmanaged tables stay plain
        UUID text inputs, and so do FKs to an admin the principal may
        not ``VIEW``: listing its rows' labels in a select would read
        that model through another one's form.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.

        Returns:
            dict[str, list[tuple[str, str]]]: Field → ``(value, label)``
            options, capped at ``FK_OPTION_CAP`` rows.

        Notes:
            Fields listed in ``autocomplete_fields`` are skipped: those are
            searched on demand over HTMX and must never be pre-loaded, which
            is the whole point of marking them autocomplete.
        """
        _allows = self.allows
        site = self.site
        options: dict[str, list[tuple[str, str]]] = {}
        for field_name, table in fk_fields(admin).items():
            if field_name in admin.autocomplete_fields:
                continue
            referenced = site.get(table)
            if referenced is None or not await _allows(
                principal, referenced, AdminPermissionEnum.VIEW
            ):
                continue
            rows = await referenced.build_repository(db_session).list(
                where=await referenced.scope_for(principal)
            )
            options[field_name] = [
                (str(row.id), fk_label(referenced, row)) for row in rows[:FK_OPTION_CAP]
            ]
        return options

    async def fk_filter_options(
        self,
        admin: AdminModel[Any],
        field: str,
        db_session: AsyncSession,
        principal: PrincipalT,
    ) -> list[tuple[str, str]]:
        """Return ``(value, label)`` options for a FK list-filter field.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            field (str): The foreign-key column key.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.

        Returns:
            list[tuple[str, str]]: Related-row options (``[]`` when the
            target table has no registered admin, or one the principal
            may not ``VIEW``), capped at ``FK_OPTION_CAP``.
        """
        _allows = self.allows
        site = self.site
        column = sa_inspect(admin.model).columns.get(field)
        if column is None or not column.foreign_keys:
            return []
        table = next(iter(column.foreign_keys)).column.table.name
        referenced = site.get(table)
        if referenced is None or not await _allows(
            principal, referenced, AdminPermissionEnum.VIEW
        ):
            return []
        rows = await referenced.build_repository(db_session).list(
            where=await referenced.scope_for(principal)
        )
        return [
            (str(row.id), fk_label(referenced, row)) for row in rows[:FK_OPTION_CAP]
        ]

    async def filter_specs(
        self,
        admin: AdminModel[Any],
        request: Request,
        db_session: AsyncSession,
        principal: PrincipalT,
    ) -> list[FilterSpec]:
        """Build the list-view filter widgets for each ``list_filter`` field.

        Each spec is a ``select`` (bool / enum / FK, or a column listed in
        ``choices``, which offers exactly those values), a ``daterange`` (two
        date inputs) or a ``text`` input, with the active value(s)
        pre-filled.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            request (Request): The inbound request (for active values).
            db_session (AsyncSession): The DB session (for FK options).
            principal (PrincipalT): The signed-in admin principal (FK options
                need ``VIEW`` on the referenced admin).

        Returns:
            list[FilterSpec]: Widget descriptors for the template.
        """
        _fk_filter_options = self.fk_filter_options
        _t = self.t
        specs: list[FilterSpec] = []
        for field in admin.list_filter:
            kind = _filter_kind(admin, field)
            label = admin.label_for(field, locale=self.site.locale)
            if kind == "date":
                value_from = request.query_params.get(f"filter_{field}_from", "")
                value_to = request.query_params.get(f"filter_{field}_to", "")
                specs.append(
                    {
                        "field": field,
                        "label": label,
                        "type": "daterange",
                        "value_from": value_from,
                        "value_to": value_to,
                        "shortcuts": [
                            {
                                "label": shortcut_label,
                                "url": _date_shortcut_url(request, field, start, end),
                                "active": value_from == start.isoformat()
                                and value_to == end.isoformat(),
                            }
                            for shortcut_label, (start, end) in zip(
                                (
                                    _t("filter.shortcut.today"),
                                    _t("filter.shortcut.last_7_days"),
                                    _t("filter.shortcut.last_30_days"),
                                    _t("filter.shortcut.this_month"),
                                    _t("filter.shortcut.last_month"),
                                ),
                                _date_shortcut_ranges(
                                    datetime.now(admin.display_tzinfo or UTC).date()
                                ),
                                strict=True,
                            )
                        ],
                    }
                )
                continue
            if field in admin.choices:
                active = request.query_params.get(f"filter_{field}", "")
                specs.append(
                    {
                        "field": field,
                        "label": label,
                        "type": "select",
                        "options": [
                            {"value": v, "label": lbl, "selected": active == v}
                            for v, lbl in admin.choices[field]
                        ],
                    }
                )
                continue
            if kind in ("bool", "enum", "fk"):
                active = request.query_params.get(f"filter_{field}", "")
                if kind == "bool":
                    pairs = [("true", _t("common.yes")), ("false", _t("common.no"))]
                elif kind == "enum":
                    enum_cls = _filter_python_type(admin, field)
                    pairs = _enum_filter_options(enum_cls) if enum_cls else []
                else:
                    pairs = await _fk_filter_options(
                        admin, field, db_session, principal
                    )
                specs.append(
                    {
                        "field": field,
                        "label": label,
                        "type": "select",
                        "options": [
                            {"value": v, "label": lbl, "selected": active == v}
                            for v, lbl in pairs
                        ],
                    }
                )
                continue
            specs.append(
                {
                    "field": field,
                    "label": label,
                    "type": "text",
                    "value": request.query_params.get(f"filter_{field}", ""),
                }
            )
        return specs
