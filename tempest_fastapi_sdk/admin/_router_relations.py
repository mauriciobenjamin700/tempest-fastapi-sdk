"""Relation, many-to-many and activity helpers of the admin router context.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import (
    Request,
)
from sqlalchemy import ColumnElement, func, select
from sqlalchemy import inspect as sa_inspect
from starlette.datastructures import FormData

from tempest_fastapi_sdk.admin._router_base import (
    FK_OPTION_CAP,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _identity_value,
    _localized,
)
from tempest_fastapi_sdk.admin._router_records import (
    _ACTIVITY_SCAN_FACTOR,
    _RestoredRow,
)
from tempest_fastapi_sdk.admin._router_scope import AdminRouterScopeContext
from tempest_fastapi_sdk.admin._router_views import (
    ActivityEntry,
    M2MDetailBlock,
    RelatedCountColumn,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.display import (
    humanize_field,
)
from tempest_fastapi_sdk.admin.forms import (
    FormField,
    fk_fields,
    fk_label,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.db.enum_list import unreadable_lists
from tempest_fastapi_sdk.db.model import BaseModel

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db.audit import BaseAuditLogModel


class AdminRouterRelationsContext(AdminRouterScopeContext[PrincipalT]):
    """Relation, many-to-many and activity helpers of the admin router context."""

    async def decorate_autocomplete_fields(
        self,
        admin: AdminModel[Any],
        fields: list[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
    ) -> None:
        """Fill in the search URL + current label for autocomplete fields.

        The current row's label is left out when the principal may not
        ``VIEW`` the referenced admin, the same rule the search endpoint
        applies.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            fields (list[Any]): The form fields to mutate in place.
            db_session (AsyncSession): The DB session, used to resolve the
                label of the currently-selected row (one lookup per field).
            principal (PrincipalT): The signed-in admin principal.
        """
        _allows = self.allows
        _get_scoped = self.get_scoped
        prefix = self.prefix
        site = self.site
        tables = fk_fields(admin)
        slug = admin.get_slug()
        for form_field in fields:
            if form_field.widget != "autocomplete":
                continue
            form_field.autocomplete_url = (
                f"{prefix}/m/{slug}/autocomplete/{form_field.name}"
            )
            table = tables.get(form_field.name)
            referenced = site.get(table) if table else None
            if referenced is None or not form_field.value:
                continue
            if not await _allows(principal, referenced, AdminPermissionEnum.VIEW):
                continue
            current = await _get_scoped(
                referenced, db_session, principal, str(form_field.value)
            )
            if current is not None:
                form_field.display_label = fk_label(referenced, current)

    async def actor_label(
        self, principal: PrincipalT, db_session: AsyncSession, uid: object
    ) -> str | None:
        """Name the author of a change, within the user admin's scope.

        When the principal's model is registered with a ``row_scope``, the
        name is shown only for a user the signed-in principal may ``VIEW``
        and reaches through that scope; any other author is shown by id, so
        neither the audit panel nor the dashboard feed reads another
        tenant's users. A principal that is not a model (an LDAP entry, an
        IAM identity) has no admin and so no scope: it is named by
        :meth:`AdminAuthBackend.display_name`, like the principal of a model
        that is not registered.

        Args:
            principal (PrincipalT): The signed-in admin principal.
            db_session (AsyncSession): The DB session.
            uid (object): The stored actor id.

        Returns:
            str | None: The display name, the id, or ``None``.
        """
        _allows = self.allows
        auth_backend = self.auth_backend
        site = self.site
        if uid is None:
            return None
        actor = await auth_backend.load_principal(db_session, str(uid))
        if actor is None:
            return str(uid)
        actor_admin = site.get(type(actor)) if isinstance(actor, BaseModel) else None
        if actor_admin is not None and actor_admin.row_scope is not None:
            if not await _allows(principal, actor_admin, AdminPermissionEnum.VIEW):
                return str(uid)
            visible = await actor_admin.build_repository(db_session).count(
                {"id": getattr(actor, "id", None)},
                where=await actor_admin.scope_for(principal),
            )
            if not visible:
                return str(uid)
        return auth_backend.display_name(actor)

    def related_admin(self, model: type[BaseModel]) -> tuple[AdminModel[Any], bool]:
        """Return the admin a page asks about rows of another ``model``.

        Args:
            model (type[BaseModel]): The related model.

        Returns:
            tuple[AdminModel[Any], bool]: The model's registered admin and
            ``True``, or a throwaway ``AdminModel(model)`` and ``False`` when
            it is not registered, so a policy that decides by
            ``admin.model`` answers the same.
        """
        site = self.site
        registered = site.get(model)
        if registered is not None:
            return registered, True
        return AdminModel(model, can_create=False), False

    async def m2m_targets(
        self, admin: AdminModel[Any], principal: PrincipalT
    ) -> dict[str, tuple[AdminModel[Any], bool]]:
        """Return the many-to-many fields the principal may see the target of.

        Args:
            admin (AdminModel[Any]): The admin being rendered or written.
            principal (PrincipalT): The signed-in admin principal.

        Returns:
            dict[str, tuple[AdminModel[Any], bool]]: Field to the target's
            admin and whether it is registered, for every ``m2m_fields``
            entry whose target the principal may ``VIEW``. A field left out
            is neither rendered nor written, so its stored links stay.
        """
        _allows = self.allows
        _related_admin = self.related_admin
        relationships = sa_inspect(admin.model).relationships
        targets: dict[str, tuple[AdminModel[Any], bool]] = {}
        for name in admin.m2m_fields:
            target, registered = _related_admin(relationships[name].mapper.class_)
            if await _allows(principal, target, AdminPermissionEnum.VIEW):
                targets[name] = (target, registered)
        return targets

    async def load_m2m(
        self, db_session: AsyncSession, instance: BaseModel, names: Collection[str]
    ) -> None:
        """Load the named many-to-many collections of a stored row.

        Reading an unloaded collection from async code would emit sync IO;
        ``refresh`` with the attribute names loads them inside the greenlet.

        Args:
            db_session (AsyncSession): The DB session.
            instance (BaseModel): The stored row.
            names (Collection[str]): The relationship attributes to load.
        """
        if names:
            await db_session.refresh(instance, attribute_names=list(names))

    async def reachable_ids(
        self,
        target: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        rows: list[Any],
    ) -> set[UUID | int]:
        """Return the ids of ``rows`` inside the target admin's scope.

        Args:
            target (AdminModel[Any]): The admin of the rows.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            rows (list[Any]): Rows of ``target.model``.

        Returns:
            set[UUID | int]: Every id when the target declares no scope; otherwise
            the ids the scope keeps, read in one query.
        """
        ids = [row.id for row in rows]
        scope = await target.scope_for(principal)
        if scope is None or not ids:
            return set(ids)
        result = await db_session.execute(
            select(target.model.id).where(target.model.id.in_(ids), scope)
        )
        return set(result.scalars().all())

    def m2m_order(
        self, target: AdminModel[Any]
    ) -> tuple[ColumnElement[datetime], ColumnElement[UUID | int]]:
        """Return the deterministic order of a many-to-many target's rows.

        Args:
            target (AdminModel[Any]): The target admin.

        Returns:
            tuple[ColumnElement[datetime], ColumnElement[UUID | int]]:
            ``created_at`` then ``id``, so equal timestamps
            still sort the same way on every request.
        """
        return (target.model.created_at, target.model.id)

    async def m2m_option_rows(
        self, target: AdminModel[Any], db_session: AsyncSession, principal: PrincipalT
    ) -> list[BaseModel]:
        """Read the options of a many-to-many field.

        Args:
            target (AdminModel[Any]): The target admin.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.

        Returns:
            list[BaseModel]: The first ``FK_OPTION_CAP`` target rows inside its
            scope, in :func:`_m2m_order`, read with ``LIMIT`` in the SQL.
        """
        _m2m_order = self.m2m_order
        stmt = select(target.model).order_by(*_m2m_order(target))
        scope = await target.scope_for(principal)
        if scope is not None:
            stmt = stmt.where(scope)
        return list((await db_session.execute(stmt.limit(FK_OPTION_CAP))).scalars())

    async def m2m_extra_rows(
        self,
        target: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        ids: list[Any],
    ) -> list[BaseModel]:
        """Read the selected rows the option cap left out.

        Scope and cap go in the same statement — ``WHERE id IN (...) AND
        <scope> ORDER BY created_at, id LIMIT FK_OPTION_CAP`` — so an id
        outside the scope never takes the place of one inside it.

        Args:
            target (AdminModel[Any]): The target admin.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            ids (list[Any]): Selected ids not among the options.

        Returns:
            list[BaseModel]: The reachable rows among ``ids``, at most
            ``FK_OPTION_CAP``.
        """
        _m2m_order = self.m2m_order
        if not ids:
            return []
        stmt = (
            select(target.model)
            .where(target.model.id.in_(ids))
            .order_by(*_m2m_order(target))
        )
        scope = await target.scope_for(principal)
        if scope is not None:
            stmt = stmt.where(scope)
        return list((await db_session.execute(stmt.limit(FK_OPTION_CAP))).scalars())

    async def m2m_form_fields(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        *,
        instance: BaseModel | _RestoredRow | None = None,
        submitted: Any | None = None,
        errors: Any | None = None,
        locked: Collection[str] = (),
    ) -> list[FormField]:
        """Build a multi-select per many-to-many field the principal may see.

        The options are the target rows inside the target admin's scope,
        read with ``LIMIT FK_OPTION_CAP`` in the SQL. A selected row the
        principal reaches that the cap left out (a link on the edit form, an
        id on a re-render) is added as one more selected option, read in
        one scoped query, so saving without touching the field keeps it — the
        foreign-key ``<select>`` does the same. At most ``FK_OPTION_CAP`` such
        ids are looked up, so a forged re-render cannot ask for an unbounded
        ``IN`` list. A stored link outside the
        scope is not rendered at all; the save keeps it
        (:func:`_parse_m2m`), so the operator neither sees nor removes it.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            instance (BaseModel | _RestoredRow | None): The stored row,
                with its collections loaded (:func:`_load_m2m`), on the edit
                form; the audit snapshot on the restore form.
            submitted (Any | None): The submitted form (or a prefill
                mapping of field to id list) to re-render.
            errors (Any | None): Per-field error messages.
            locked (Collection[str]): Fields locked for this form
                (``readonly_fields`` / ``readonly_fields_for``); left out.

        Returns:
            list[FormField]: One ``multiselect`` field per visible relation.
        """
        _m2m_extra_rows = self.m2m_extra_rows
        _m2m_option_rows = self.m2m_option_rows
        _m2m_targets = self.m2m_targets
        fields: list[FormField] = []
        for name, (target, _registered) in (
            await _m2m_targets(admin, principal)
        ).items():
            if name in locked:
                continue
            rows = await _m2m_option_rows(target, db_session, principal)
            options = [(str(row.id), fk_label(target, row)) for row in rows]
            offered = {value for value, _label in options}
            selected: list[str]
            if submitted is not None:
                raw: Any = (
                    submitted.getlist(name)
                    if hasattr(submitted, "getlist")
                    else submitted.get(name, [])
                )
                values = raw if isinstance(raw, list | tuple) else [raw]
                selected = [str(value) for value in values if value]
            elif instance is not None:
                selected = [str(row.id) for row in getattr(instance, name)]
            else:
                selected = []
            beyond = [
                value
                for value in (_identity_value(target.model.id, raw) for raw in selected)
                if value is not None and str(value) not in offered
            ]
            for row in await _m2m_extra_rows(target, db_session, principal, beyond):
                options.append((str(row.id), fk_label(target, row)))
                offered.add(str(row.id))
            fields.append(
                FormField(
                    name=name,
                    label=humanize_field(name),
                    widget="multiselect",
                    value=[value for value in selected if value in offered],
                    options=options,
                    error=(errors or {}).get(name),
                )
            )
        return fields

    async def parse_m2m(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        form: FormData,
        *,
        instance: BaseModel | None = None,
        locked: Collection[str] = (),
    ) -> tuple[dict[str, list[BaseModel]], dict[str, str]]:
        """Read the posted many-to-many selections into the sets to store.

        Every posted id must name a target row inside the target admin's
        scope; one that does not exist, or that the scope hides, refuses the
        field with the same "does not exist" error, so a forged ``POST``
        learns nothing about other tenants' ids. On an edit, the links the
        row already has outside the scope are added back to the set, since
        the form never showed them; posting one of their ids is accepted as
        the no-op it is. So are the reachable links the form could not render
        (past the option cap and past the cap of extra selected options): a
        link is only removed when the form offered it and it came back
        unselected. A field whose target the principal may not ``VIEW``
        is not read at all, which keeps every stored link of it, and so is a
        field in ``locked`` (``readonly_fields``, or what
        ``readonly_fields_for`` returns for the row).

        Args:
            admin (AdminModel[Any]): The admin being written.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            form (FormData): The submitted form.
            instance (BaseModel | None): The stored row, with its collections
                loaded, on an edit.
            locked (Collection[str]): Fields locked for this write; not read.

        Returns:
            tuple[dict[str, list[BaseModel]], dict[str, str]]: ``(values, errors)``
            — field to the full list of target rows to store, and field to
            message for each refused field.
        """
        _m2m_extra_rows = self.m2m_extra_rows
        _m2m_option_rows = self.m2m_option_rows
        _m2m_targets = self.m2m_targets
        _reachable_ids = self.reachable_ids
        _t = self.t
        values: dict[str, list[BaseModel]] = {}
        errors: dict[str, str] = {}
        for name, (target, _registered) in (
            await _m2m_targets(admin, principal)
        ).items():
            if name in locked:
                continue
            posted = list(dict.fromkeys(str(raw) for raw in form.getlist(name) if raw))
            current = list(getattr(instance, name)) if instance is not None else []
            reachable = await _reachable_ids(target, db_session, principal, current)
            rendered = {
                row.id for row in await _m2m_option_rows(target, db_session, principal)
            }
            rendered.update(
                row.id
                for row in await _m2m_extra_rows(
                    target,
                    db_session,
                    principal,
                    [row.id for row in current if row.id not in rendered],
                )
            )
            kept = [
                row
                for row in current
                if row.id not in reachable or row.id not in rendered
            ]
            kept_ids = {str(row.id) for row in kept}
            wanted = [
                _identity_value(target.model.id, raw)
                for raw in posted
                if raw not in kept_ids
            ]
            if any(value is None for value in wanted):
                errors[name] = _t("form.error.fk_missing")
                continue
            found: list[BaseModel] = []
            if wanted:
                stmt = select(target.model).where(target.model.id.in_(wanted))
                scope = await target.scope_for(principal)
                if scope is not None:
                    stmt = stmt.where(scope)
                found = list((await db_session.execute(stmt)).scalars().all())
            if len(found) != len(wanted):
                errors[name] = _t("form.error.fk_missing")
                continue
            values[name] = [*found, *kept]
        return values, errors

    async def m2m_detail(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        instance: BaseModel,
    ) -> list[M2MDetailBlock]:
        """List the linked rows of each many-to-many field on the detail view.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            instance (BaseModel): The stored row.

        Returns:
            list[M2MDetailBlock]: ``{name, items}`` per field whose target
            the principal may ``VIEW``; ``items`` holds ``{label, url}`` for
            each linked row inside the target's scope, ``url`` set when the
            target has a registered admin.
        """
        _load_m2m = self.load_m2m
        _m2m_targets = self.m2m_targets
        _reachable_ids = self.reachable_ids
        prefix = self.prefix
        targets = await _m2m_targets(admin, principal)
        await _load_m2m(db_session, instance, targets)
        blocks: list[M2MDetailBlock] = []
        for name, (target, registered) in targets.items():
            current = list(getattr(instance, name))
            reachable = await _reachable_ids(target, db_session, principal, current)
            blocks.append(
                {
                    "name": name,
                    "items": [
                        {
                            "label": fk_label(target, row),
                            "url": f"{prefix}/m/{target.get_slug()}/"
                            f"{getattr(row, target.identity_field)}"
                            if registered
                            else None,
                        }
                        for row in current
                        if row.id in reachable
                    ],
                }
            )
        return blocks

    async def related_count_columns(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        items: list[Any],
    ) -> list[RelatedCountColumn]:
        """Count, per row of a list page, the child rows of each ``related_counts``.

        One ``SELECT fk, COUNT(*) ... WHERE fk IN (<page>) GROUP BY fk`` per
        :class:`~tempest_fastapi_sdk.admin.RelatedCount`, with the child
        admin's ``row_scope`` in its ``WHERE``, whatever the page size. A
        child the principal may not ``VIEW`` drops its column.

        Args:
            admin (AdminModel[Any]): The parent admin.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            items (list[Any]): The rows of the page.

        Returns:
            list[RelatedCountColumn]: ``{label, cells}`` per visible count;
            ``cells`` holds ``{count, url}`` per row, in page order, ``url``
            filtering the child's list by the parent when the child has a
            registered admin.
        """
        _allows = self.allows
        _related_admin = self.related_admin
        prefix = self.prefix
        columns: list[RelatedCountColumn] = []
        for related in admin.related_counts:
            child, registered = _related_admin(related.model)
            if not await _allows(principal, child, AdminPermissionEnum.VIEW):
                continue
            keys = [getattr(item, related.target_column, None) for item in items]
            counts: dict[str, int] = {}
            present = [key for key in keys if key is not None]
            if present:
                fk = getattr(related.model, related.fk_field)
                stmt = select(fk, func.count()).where(fk.in_(present)).group_by(fk)
                scope = await child.scope_for(principal)
                if scope is not None:
                    stmt = stmt.where(scope)
                counts = {
                    str(key): int(total)
                    for key, total in (await db_session.execute(stmt)).all()
                }
            base = (
                f"{prefix}/m/{related.get_slug()}/?"
                if registered and related.fk_field not in child.hidden_field_names()
                else None
            )
            columns.append(
                {
                    "label": related.label or child.get_verbose_name_plural(),
                    "cells": [
                        {
                            "count": counts.get(str(key), 0),
                            "url": base
                            + urlencode({f"filter_{related.fk_field}": str(key)})
                            if base is not None and key is not None
                            else None,
                        }
                        for key in keys
                    ],
                }
            )
        return columns

    def parent_filter_fields(self, admin: AdminModel[Any]) -> list[str]:
        """Return the foreign keys a parent's count link filters this list by.

        A :class:`~tempest_fastapi_sdk.admin.RelatedCount` links to the
        child's list with ``?filter_<fk>=<id>``; the list honours that key
        even when ``<fk>`` is not in the child's ``list_filter``.

        Args:
            admin (AdminModel[Any]): The child admin whose list is served.

        Returns:
            list[str]: The foreign-key columns, without the ones
            ``list_filter`` already covers and the ones the child hides
            (:meth:`AdminModel.hidden_field_names`): filtering on a column the
            list never shows would answer, row count by row count, what it
            holds.
        """
        site = self.site
        slug = admin.get_slug()
        hidden = admin.hidden_field_names()
        fields: list[str] = []
        for parent in site.iter_models():
            for related in parent.related_counts:
                if (
                    related.get_slug() == slug
                    and related.fk_field not in admin.list_filter
                    and related.fk_field not in hidden
                    and related.fk_field not in fields
                ):
                    fields.append(related.fk_field)
        return fields

    async def parent_filter_chips(
        self,
        admin: AdminModel[Any],
        request: Request,
        db_session: AsyncSession,
        principal: PrincipalT,
        fields: list[str],
    ) -> list[dict[str, str]]:
        """Describe the parent filters a count link applied to this list.

        Args:
            admin (AdminModel[Any]): The child admin whose list is served.
            request (Request): The inbound request.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal.
            fields (list[str]): :func:`_parent_filter_fields` of ``admin``.

        Returns:
            list[dict[str, str]]: ``{field, value, clear_url}`` per active
            filter; ``value`` is the parent row's label when the principal
            may ``VIEW`` its admin and reaches it, the raw id otherwise.
        """
        _allows = self.allows
        _get_scoped = self.get_scoped
        site = self.site
        chips: list[dict[str, str]] = []
        columns = sa_inspect(admin.model).columns
        for field in fields:
            raw = request.query_params.get(f"filter_{field}")
            if not raw:
                continue
            label = raw
            column = columns.get(field)
            if column is not None and column.foreign_keys:
                parent = site.get(next(iter(column.foreign_keys)).column.table.name)
                if parent is not None and await _allows(
                    principal, parent, AdminPermissionEnum.VIEW
                ):
                    row = await _get_scoped(parent, db_session, principal, raw)
                    if row is not None:
                        label = fk_label(parent, row)
            remaining = {
                key: value
                for key, value in request.query_params.items()
                if key not in (f"filter_{field}", "page")
            }
            chips.append(
                {
                    "field": humanize_field(field),
                    "value": label,
                    "clear_url": "?" + urlencode(remaining),
                }
            )
        return chips

    async def recent_activity(
        self, principal: PrincipalT, db_session: AsyncSession
    ) -> list[ActivityEntry]:
        """Collect the dashboard's feed of the latest audited changes.

        For every registered admin with an ``audit_model`` the principal may
        ``VIEW``, the newest entries are read — one query per audit table,
        at most ``recent_activity * _ACTIVITY_SCAN_FACTOR`` rows — and then
        matched against the rows they name with one query per model that
        carries the model's ``row_scope``. An entry whose row is outside the
        scope is dropped before anything about it is rendered; so is one
        whose row no longer exists when the model is scoped, since nothing
        proves it was reachable. The rest are merged newest first and cut
        at ``recent_activity``.

        Args:
            principal (PrincipalT): The signed-in admin principal.
            db_session (AsyncSession): The DB session.

        Returns:
            list[ActivityEntry]: ``{at, action, model, label, url, actor}``
            per entry, newest first; ``[]`` when the feed is off.
        """
        _actor_label = self.actor_label
        _allows = self.allows
        prefix = self.prefix
        site = self.site
        limit = site.recent_activity
        if not limit:
            return []
        tables: dict[type[BaseAuditLogModel], dict[str, AdminModel[Any]]] = {}
        for admin in site.iter_models():
            if admin.audit_model is None:
                continue
            if not await _allows(principal, admin, AdminPermissionEnum.VIEW):
                continue
            tables.setdefault(admin.audit_model, {})[admin.model.__name__] = admin
        candidates: list[tuple[Any, AdminModel[Any]]] = []
        for audit_model, admins in tables.items():
            result = await db_session.execute(
                select(audit_model)
                .where(audit_model.entity.in_(list(admins)))
                .order_by(audit_model.created_at.desc())
                .limit(limit * _ACTIVITY_SCAN_FACTOR)
            )
            candidates.extend(
                (entry, admins[entry.entity]) for entry in result.scalars().all()
            )
        wanted: dict[str, set[object]] = {}
        for entry, admin in candidates:
            value = _identity_value(admin.model.id, entry.entity_id)
            if value is not None:
                wanted.setdefault(admin.get_slug(), set()).add(value)
        rows: dict[str, dict[str, Any]] = {}
        for slug, ids in wanted.items():
            owner = site.get(slug)
            assert owner is not None
            stmt = select(owner.model).where(owner.model.id.in_(list(ids)))
            scope = await owner.scope_for(principal)
            if scope is not None:
                stmt = stmt.where(scope)
            with unreadable_lists(keep=True):
                found = (await db_session.execute(stmt)).scalars().all()
            rows[slug] = {str(row.id): row for row in found}
        candidates.sort(key=lambda pair: pair[0].created_at, reverse=True)
        actors: dict[str, str | None] = {}
        feed: list[ActivityEntry] = []
        for entry, admin in candidates:
            slug = admin.get_slug()
            row = rows.get(slug, {}).get(entry.entity_id)
            if row is None and admin.row_scope is not None:
                continue
            actor_key = "" if entry.actor is None else str(entry.actor)
            if actor_key not in actors:
                actors[actor_key] = await _actor_label(
                    principal, db_session, entry.actor
                )
            feed.append(
                {
                    "at": _localized(entry.created_at, admin.display_tzinfo),
                    "action": entry.action,
                    "model": admin.get_verbose_name(),
                    "label": fk_label(admin, row) if row is not None else None,
                    "url": f"{prefix}/m/{slug}/{getattr(row, admin.identity_field)}"
                    if row is not None
                    else None,
                    "actor": actors[actor_key],
                }
            )
            if len(feed) == limit:
                break
        return feed
