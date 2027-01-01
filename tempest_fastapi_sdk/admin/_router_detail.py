"""Detail-page and impersonation helpers; the complete admin router context.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any

from fastapi import (
    Request,
    status,
)
from fastapi.responses import HTMLResponse
from sqlalchemy import JSON, select
from sqlalchemy import inspect as sa_inspect

from tempest_fastapi_sdk.admin._router_forms import AdminRouterFormsContext
from tempest_fastapi_sdk.admin._router_queries import (
    _localized,
)
from tempest_fastapi_sdk.admin._router_records import (
    _AUDIT_FIELDS,
    _AUDIT_HISTORY_LIMIT,
    _INLINE_ROW_LIMIT,
    _audit_event_name,
    _build_editable_inline,
    _format_audit_changes,
    _restorable_values,
)
from tempest_fastapi_sdk.admin._router_views import InlineBlock, InlineCellRow
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.display import enum_list_error
from tempest_fastapi_sdk.admin.forms import json_form_value
from tempest_fastapi_sdk.admin.impersonation import (
    ADMIN_IMPERSONATION_EVENT,
    ADMIN_IMPERSONATION_FAILED_EVENT,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.db.enum_list import EnumList, UnreadableEnumList
from tempest_fastapi_sdk.db.model import BaseModel

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class AdminRouterContext(AdminRouterFormsContext[PrincipalT]):
    """Detail-page and impersonation helpers; the complete admin router context."""

    async def detail_response(
        self,
        request: Request,
        admin: AdminModel[Any],
        slug: str,
        identity: str,
        instance: BaseModel,
        principal: PrincipalT,
        session: AdminSession,
        db_session: AsyncSession,
        *,
        inline_overrides: dict[str, list[tuple[str, dict[str, str], dict[str, str]]]]
        | None = None,
        inline_error: str | None = None,
        status_code: int = status.HTTP_200_OK,
        flash: str = "",
        flash_cat: str = "success",
    ) -> HTMLResponse:
        """Render the detail view for ``instance``.

        Shared by the read-only GET and the inline-formset POST error
        path (which passes ``inline_overrides`` so the formset re-renders
        the submitted values + per-field errors).

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The parent admin.
            slug (str): The parent admin slug.
            identity (str): The parent identity value.
            instance (BaseModel): The parent row.
            principal (PrincipalT): The signed-in principal.
            session (AdminSession): The validated session.
            db_session (AsyncSession): The DB session.
            inline_overrides (dict | None): Submitted inline rows to
                re-render on error, keyed by child slug.
            inline_error (str | None): A banner message for the inline.
            status_code (int): HTTP status (``400`` on inline errors).
            flash (str): A one-off message shown above the fields.
            flash_cat (str): Its category: ``success``, ``warning``, ``error``.

        Returns:
            HTMLResponse: The rendered detail template.

        Notes:
            Two column groups are held back from the field list:
            :meth:`AdminModel.hidden_field_names` (``hashed_password``,
            ``password_fields``, ``exclude_fields``) is never shown — not
            in the fields and not in the audit timeline's before/after
            rows — and the audit/timestamp
            columns move to the dedicated audit panel further down the page.
            ``JSON`` columns are pretty-printed, mirroring what the edit
            form's JSON widget does, so the two views read the same.
        """
        _actor_label = self.actor_label
        _allows = self.allows
        _build_inlines = self.build_inlines
        _m2m_detail = self.m2m_detail
        _may_impersonate = self.may_impersonate
        _render = self.render
        auth_backend = self.auth_backend
        prefix = self.prefix
        columns = admin.column_names()
        readonly = admin.readonly_field_names_for(instance)
        model_columns = sa_inspect(admin.model).columns
        json_columns: set[str] = set()
        invalid_columns: dict[str, str] = {}
        fields: list[tuple[str, Any]] = []
        hidden_columns = admin.hidden_field_names()
        for column in columns:
            if column in hidden_columns or column in _AUDIT_FIELDS:
                continue
            raw_value = _localized(
                getattr(instance, column, None),
                admin.display_tzinfo,
            )
            col = model_columns.get(column)
            if (
                col is not None
                and isinstance(col.type, JSON | EnumList)
                and raw_value is not None
            ):
                if isinstance(raw_value, UnreadableEnumList):
                    invalid_columns[column] = enum_list_error(
                        raw_value.enum_class, raw_value.reason, self.site.locale
                    )
                raw_value = json.dumps(
                    json_form_value(raw_value),
                    indent=2,
                    ensure_ascii=False,
                    sort_keys=True,
                )
                json_columns.add(column)
            fields.append((column, raw_value))

        async def _actor(uid: Any) -> str | None:
            """Name the author of a change (see :func:`_actor_label`).

            Args:
                uid (object): The stored actor id.

            Returns:
                str | None: The display name, the id, or ``None``.
            """
            return await _actor_label(principal, db_session, uid)

        audit = {
            "created_at": _localized(
                getattr(instance, "created_at", None),
                admin.display_tzinfo,
            ),
            "updated_at": _localized(
                getattr(instance, "updated_at", None),
                admin.display_tzinfo,
            ),
            "created_by": await _actor(getattr(instance, "created_by", None)),
            "updated_by": await _actor(getattr(instance, "updated_by", None)),
            "has_actors": "created_by" in columns or "updated_by" in columns,
        }

        can_edit = admin.can_edit and await _allows(
            principal, admin, AdminPermissionEnum.EDIT
        )
        history: list[dict[str, Any]] = []
        if admin.audit_model is not None:
            audit_model = admin.audit_model
            entity_id = str(getattr(instance, "id", identity))
            result = await db_session.execute(
                select(audit_model)
                .where(audit_model.entity == admin.model.__name__)
                .where(audit_model.entity_id == entity_id)
                .order_by(audit_model.created_at.desc())
                .limit(_AUDIT_HISTORY_LIMIT)
            )
            for entry in result.scalars().all():
                restorable = can_edit and bool(
                    _restorable_values(admin, instance, entry)
                )
                history.append(
                    {
                        "action": entry.action,
                        "event": _audit_event_name(entry),
                        "impersonation": _audit_event_name(entry)
                        == ADMIN_IMPERSONATION_EVENT,
                        "impersonation_failed": _audit_event_name(entry)
                        == ADMIN_IMPERSONATION_FAILED_EVENT,
                        "at": entry.created_at,
                        "actor": await _actor(entry.actor) or entry.actor,
                        "changes": [
                            row
                            for row in _format_audit_changes(
                                entry.action, entry.changes
                            )
                            if row["field"] not in hidden_columns
                        ],
                        "context": entry.context,
                        "restore_url": (
                            f"{prefix}/m/{slug}/{identity}/restore/{entry.id}"
                            if restorable
                            else None
                        ),
                    }
                )

        inlines = await _build_inlines(
            admin,
            instance,
            db_session,
            principal,
            slug,
            identity,
            overrides=inline_overrides,
        )
        links = await _m2m_detail(admin, db_session, principal, instance)

        return _render(
            request,
            "detail.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "identity": identity,
                "fields": fields,
                "json_columns": json_columns,
                "invalid_columns": invalid_columns,
                "upload_urls": {
                    name: f"{prefix}/m/{slug}/{identity}/upload/{name}"
                    for name in admin.upload_fields
                    if getattr(instance, name, None)
                },
                "readonly": readonly,
                "audit": audit,
                "history": history,
                "inlines": inlines,
                "inline_error": inline_error,
                "flash": flash,
                "flash_cat": flash_cat,
                "can_edit": can_edit,
                "can_delete": admin.can_delete
                and await _allows(principal, admin, AdminPermissionEnum.DELETE),
                "edit_url": f"{prefix}/m/{slug}/{identity}/edit",
                "delete_url": f"{prefix}/m/{slug}/{identity}/delete",
                "links": links,
                "duplicate_url": f"{prefix}/m/{slug}/{identity}/duplicate"
                if admin.can_duplicate
                and admin.can_create
                and await _allows(principal, admin, AdminPermissionEnum.CREATE)
                else None,
                "impersonate_url": (
                    f"{prefix}/m/{slug}/{identity}/impersonate"
                    if await _may_impersonate(principal, admin, instance, db_session)
                    else None
                ),
            },
            status_code=status_code,
        )

    async def build_inlines(
        self,
        admin: AdminModel[Any],
        instance: BaseModel,
        db_session: AsyncSession,
        principal: PrincipalT,
        parent_slug: str,
        parent_identity: str,
        *,
        overrides: dict[str, list[tuple[str, dict[str, str], dict[str, str]]]]
        | None = None,
    ) -> list[InlineBlock]:
        """Build the related-child blocks for a parent's detail view.

        For each configured :class:`Inline`, queries the child rows that
        reference ``instance`` via the inline's ``fk_field``. A read-only
        inline packages the rows as a table with links to the child admin
        (when registered); an ``editable`` inline whose child admin allows
        editing packages them as an in-place formset (one input row per
        child, plus a blank add row when the principal may ``CREATE`` and
        a delete box when it may ``DELETE``).

        An inline is left out entirely when the principal may not ``VIEW``
        the child admin; the rows are that model's data, whichever page
        renders them. A child with no registered admin is judged through a
        throwaway ``AdminModel(child)``: the access policy is asked about
        it like any other admin, and its :meth:`AdminModel.hidden_field_names`
        filters the columns, so ``hashed_password`` and the model's
        ``__secret_columns__`` never reach the table.

        Args:
            admin (AdminModel[Any]): The parent admin.
            instance (BaseModel): The parent row.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal (for the
                per-child VIEW, EDIT, CREATE and DELETE checks).
            parent_slug (str): The parent's admin slug (for the formset
                POST action URL).
            parent_identity (str): The parent's identity value.
            overrides (dict[str, list[...]] | None): For an error
                re-render, maps a child slug to the submitted rows
                ``(rowkey, values, errors)`` so the formset shows what the
                user typed plus per-field errors instead of DB values.

        Returns:
            list[InlineBlock]: One entry per inline, ready for the
            template.
        """
        _allows = self.allows
        prefix = self.prefix
        site = self.site
        parent_id = getattr(instance, "id", None)
        overrides = overrides or {}
        blocks: list[InlineBlock] = []
        for inline in admin.inlines:
            child_slug = inline.get_slug()
            child_admin = site.get(child_slug)
            view_admin = (
                child_admin
                if child_admin is not None
                else AdminModel(inline.model, can_create=False)
            )
            if not await _allows(principal, view_admin, AdminPermissionEnum.VIEW):
                continue
            repository = view_admin.build_repository(db_session)
            children = await repository.list(
                {inline.fk_field: parent_id},
                where=await view_admin.scope_for(principal),
            )
            if inline.list_display is not None:
                display = inline.list_display
            else:
                display = view_admin.resolved_list_display()
            child_hidden = view_admin.hidden_field_names()
            display = [name for name in display if name not in child_hidden]

            editable = (
                inline.editable
                and child_admin is not None
                and child_admin.can_edit
                and await _allows(principal, child_admin, AdminPermissionEnum.EDIT)
            )
            if editable and child_admin is not None:
                blocks.append(
                    _build_editable_inline(
                        inline,
                        child_admin,
                        children,
                        f"{prefix}/m/{parent_slug}/{parent_identity}"
                        f"/inlines/{child_slug}",
                        overrides.get(child_slug),
                        can_create=child_admin.can_create
                        and await _allows(
                            principal, child_admin, AdminPermissionEnum.CREATE
                        ),
                        can_delete=inline.can_delete
                        and child_admin.can_delete
                        and await _allows(
                            principal, child_admin, AdminPermissionEnum.DELETE
                        ),
                        locale=site.locale,
                    )
                )
                continue

            rows: list[InlineCellRow] = [
                {
                    "id": str(getattr(child, "id", "")),
                    "cells": [(col, getattr(child, col, None)) for col in display],
                    "url": (
                        f"{prefix}/m/{child_slug}/{getattr(child, 'id', '')}"
                        if child_admin is not None
                        else None
                    ),
                }
                for child in children[:_INLINE_ROW_LIMIT]
            ]
            can_add = (
                child_admin is not None
                and child_admin.can_create
                and await _allows(principal, child_admin, AdminPermissionEnum.CREATE)
            )
            add_url = (
                f"{prefix}/m/{child_slug}/new?{inline.fk_field}={parent_id}"
                if can_add
                else None
            )
            blocks.append(
                {
                    "label": inline.get_label(),
                    "admin": child_admin,
                    "editable": False,
                    "columns": display,
                    "rows": rows,
                    "add_url": add_url,
                    "total": len(children),
                    "truncated": len(children) > _INLINE_ROW_LIMIT,
                }
            )
        return blocks

    async def impersonation_account(
        self,
        admin: AdminModel[Any],
        instance: BaseModel,
        principal: PrincipalT,
        db_session: AsyncSession,
    ) -> object | None:
        """Resolve the account a row logs in as, inside the operator's reach.

        A sync resolver runs through ``AsyncSession.run_sync``, so a lazy
        relationship it reads (``membership.user``) loads instead of failing
        with ``MissingGreenlet``; an async one is awaited and has to load
        what it reads itself. When the account's class has a registered
        admin with a ``row_scope``, the account must be inside that scope for
        the operator — otherwise a row of tenant A could hand out a user of
        tenant B. An account that is not a model has no admin to scope it
        and is returned as is, like one of an unregistered model.

        Args:
            admin (AdminModel[Any]): The row's admin.
            instance (BaseModel): The row.
            principal (PrincipalT): The signed-in operator.
            db_session (AsyncSession): The DB session.

        Returns:
            object | None: The account; ``None`` when the resolver found none, the
            account has no ``id`` (nothing to put in a credential), or it is
            outside the scope of its own admin.
        """
        site = self.site
        resolver = admin.impersonate_account
        if resolver is None:
            account: object = instance
        else:
            account = await db_session.run_sync(lambda _sync: resolver(instance))
            if isinstance(account, Awaitable):
                account = await account
        if account is None or getattr(account, "id", None) is None:
            return None
        if account is instance:
            return account
        if not isinstance(account, BaseModel):
            return account
        account_admin = site.get(type(account))
        if account_admin is None:
            return account
        scope = await account_admin.scope_for(principal)
        if scope is None:
            return account
        reachable = await account_admin.build_repository(db_session).count(
            {"id": account.id}, where=scope
        )
        return account if reachable else None

    async def impersonation_refused(
        self, db_session: AsyncSession, instance: BaseModel, account: object
    ) -> bool:
        """Whether the row or the account it logs in as is an admin.

        Three checks, any one refuses: the row and the resolved account
        through :meth:`AdminAuthBackend.is_admin_account`, and the account's
        ``id`` — what the handler puts in the credential — through
        :meth:`AdminAuthBackend.is_admin_identity`, which catches a model
        whose rows share their primary key with an admin user.

        Args:
            db_session (AsyncSession): The DB session.
            instance (BaseModel): The row.
            account (object): The resolved account.

        Returns:
            bool: ``True`` to refuse.
        """
        auth_backend = self.auth_backend
        if auth_backend.is_admin_account(instance) or auth_backend.is_admin_account(
            account
        ):
            return True
        account_id = getattr(account, "id", None)
        if account_id is None:
            return False
        return await auth_backend.is_admin_identity(db_session, str(account_id))

    async def may_impersonate(
        self,
        principal: PrincipalT,
        admin: AdminModel[Any],
        instance: BaseModel,
        db_session: AsyncSession,
    ) -> bool:
        """Whether the detail view offers "log in as" for ``instance``.

        Args:
            principal (PrincipalT): The signed-in admin principal.
            admin (AdminModel[Any]): The row's admin.
            instance (BaseModel): The row, already loaded inside the scope.
            db_session (AsyncSession): The DB session.

        Returns:
            bool: ``True`` when the admin declares ``impersonate``, the
            policy grants ``IMPERSONATE``, the row has an account and
            neither is an admin.
        """
        _allows = self.allows
        _impersonation_account = self.impersonation_account
        _impersonation_refused = self.impersonation_refused
        if admin.impersonate is None:
            return False
        if not await _allows(principal, admin, AdminPermissionEnum.IMPERSONATE):
            return False
        account = await _impersonation_account(admin, instance, principal, db_session)
        if account is None:
            return False
        return not await _impersonation_refused(db_session, instance, account)
