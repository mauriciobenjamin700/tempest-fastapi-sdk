"""Edit, duplicate, inline and delete routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlencode
from uuid import UUID

from fastapi import (
    Depends,
    Form,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy import update as sa_update

from tempest_fastapi_sdk.admin._delete_refusal import (
    _DeleteRefusedError,
    refusal_json,
    wants_json,
)
from tempest_fastapi_sdk.admin._form_defaults import checked_by_default, is_untouched
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _VERSION_FIELD,
    _EditConflictError,
    _identity_value,
    _localized,
    _parse_version,
    _RowOutOfScopeError,
    _version_token,
)
from tempest_fastapi_sdk.admin._router_records import (
    _discard_uploads,
    _restorable_values,
    _RestoredRow,
    _save_uploads,
    _stamp_audit,
    _uploaded_keys,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.forms import (
    apply_password_fields,
    duplicate_values,
    inline_editable_names,
    parse_password_submission,
    parse_submission,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.exceptions import (
    AppException,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult
    from sqlalchemy.ext.asyncio import AsyncSession


def install_edit_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the edit, duplicate, inline and delete routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _allows = ctx.allows
    _check_csrf = ctx.check_csrf
    _row_session = ctx.row_session
    _delete_scoped = ctx.delete_scoped
    _detail_response = ctx.detail_response
    _fk_scope_errors = ctx.fk_scope_errors
    _form_fields = ctx.form_fields
    _get_scoped = ctx.get_scoped
    _load_m2m = ctx.load_m2m
    _m2m_targets = ctx.m2m_targets
    _parse_m2m = ctx.parse_m2m
    _reload_expired = ctx.reload_expired
    _render = ctx.render
    _require_access = ctx.require_access
    _require_admin = ctx.require_admin
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _t = ctx.t
    _write_in_scope = ctx.write_in_scope
    auth_backend = ctx.auth_backend
    prefix = ctx.prefix
    router = ctx.router
    site = ctx.site

    @router.get("/m/{slug}/{identity}/edit", name="admin_edit")
    async def edit_form(
        request: Request,
        slug: str,
        identity: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the edit form for one row.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The primary-key value from the URL.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The form template.

        Raises:
            HTTPException: ``404`` for unknown admin, disabled editing,
                or a missing row.
        """
        admin = _require_admin(slug, lambda a: a.can_edit)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.EDIT)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        await _load_m2m(db_session, instance, await _m2m_targets(admin, principal))
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "edit",
                "identity": identity,
                "form_fields": await _form_fields(
                    admin,
                    db_session,
                    principal,
                    instance=instance,
                    only=admin.editable_field_names(instance=instance),
                    with_m2m=True,
                    m2m_locked=admin.readonly_field_names_for(instance),
                ),
                "action_url": f"{prefix}/m/{slug}/{identity}/edit",
                "back_url": f"{prefix}/m/{slug}/{identity}",
                "form_error": None,
                "version_field": _VERSION_FIELD,
                "version_token": _version_token(admin, instance),
            },
        )

    @router.get("/m/{slug}/{identity}/duplicate", name="admin_duplicate")
    async def duplicate_form(
        request: Request,
        slug: str,
        identity: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the create form filled with a copy of one row.

        The values come from :func:`duplicate_values` — no identity, unique
        column, password, upload, secret or audit column — plus the source's
        many-to-many links the principal reaches. The form posts to the
        ordinary create route, so the copy passes every check a new row
        does (validation, foreign-key scope, ``row_scope`` after the write).

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The source row's identity.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: ``form.html`` in create mode.

        Raises:
            HTTPException: ``404`` when duplication is off, the admin has no
                column create form, or the source row does not exist or is
                outside the scope; ``403`` without ``VIEW`` or ``CREATE``.
        """
        admin = _require_admin(slug, lambda a: a.can_duplicate and a.can_create)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        source = await _get_scoped(admin, db_session, principal, identity)
        if source is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        prefill: dict[str, Any] = dict(duplicate_values(admin, source))
        targets = await _m2m_targets(admin, principal)
        await _load_m2m(db_session, source, targets)
        for name in targets:
            prefill[name] = [str(row.id) for row in getattr(source, name)]
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "create",
                "form_title": _t(
                    "form.title.duplicate", model=admin.get_verbose_name()
                ),
                "form_fields": await _form_fields(
                    admin,
                    db_session,
                    principal,
                    submitted=prefill,
                    creating=True,
                    with_m2m=True,
                    m2m_locked=set(admin.readonly_fields),
                ),
                "action_url": f"{prefix}/m/{slug}/new",
                "back_url": f"{prefix}/m/{slug}/{identity}",
                "form_error": None,
            },
        )

    @router.post("/m/{slug}/{identity}/edit", name="admin_edit_submit")
    async def edit_submit(
        request: Request,
        slug: str,
        identity: str,
        csrf_token: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Validate + persist edits to one row.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The primary-key value from the URL.
            csrf_token (str): CSRF token from the form.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: Redirect to the row's detail on success; the
            re-rendered form (``400``) on validation/integrity errors, and
            ``409`` when the row changed after the form was opened.

        Notes:
            Optimistic lock. The edit form carries the row's ``updated_at``
            as read when it was rendered (:data:`_VERSION_FIELD`). Before
            any column is assigned, the save issues
            ``UPDATE ... SET updated_at = updated_at WHERE id = :id AND
            updated_at = :read`` in the transaction the write then
            commits; zero rows means another save landed in between, so
            nothing is written and the form comes back with the
            operator's values, a warning and the **current** version, so
            saving again overwrites knowingly. A model without ``updated_at``,
            or a post without the field, saves as before. The inline
            formset and the bulk/custom actions take no such lock.
        """
        admin = _require_admin(slug, lambda a: a.can_edit)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.EDIT)
        _check_csrf(session, csrf_token)
        repository = admin.build_repository(db_session)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        form = await request.form()
        await _load_m2m(db_session, instance, await _m2m_targets(admin, principal))
        editable = admin.editable_field_names(instance=instance)
        data, errors = parse_submission(admin, form, only=editable, locale=site.locale)
        if admin.validate_edit is not None:
            errors.update(admin.validate_edit(instance, form))
        errors.update(
            await _fk_scope_errors(admin, db_session, principal, data, current=instance)
        )
        if not errors:
            errors.update(
                await _save_uploads(
                    admin, form, data, creating=False, locale=site.locale
                )
            )
        uploaded = _uploaded_keys(admin, data)
        passwords, password_errors = parse_password_submission(
            admin,
            form,
            creating=False,
            locale=site.locale,
        )
        errors.update(password_errors)
        links, link_errors = await _parse_m2m(
            admin,
            db_session,
            principal,
            form,
            instance=instance,
            locked=admin.readonly_field_names_for(instance),
        )
        errors.update(link_errors)
        form_error: str | None = None
        submitted_version = form.get(_VERSION_FIELD)
        version_token = (
            submitted_version
            if isinstance(submitted_version, str) and submitted_version
            else None
        )
        expected_version = _parse_version(admin, version_token)
        status_code = status.HTTP_400_BAD_REQUEST

        async def _save() -> Any:
            """Claim the read version, then assign and persist the edit.

            Returns:
                Any: The updated row.

            Raises:
                _EditConflictError: When the row's ``updated_at`` no longer
                    matches the version the form was opened with.
            """
            if expected_version is not None:
                claimed = await db_session.execute(
                    sa_update(admin.model)
                    .where(
                        admin.model.id == instance.id,
                        admin.model.updated_at == expected_version,
                    )
                    .values(updated_at=admin.model.updated_at)
                    .execution_options(synchronize_session=False)
                )
                if not cast("CursorResult[Any]", claimed).rowcount:
                    raise _EditConflictError
            for key, value in data.items():
                setattr(instance, key, value)
            for name, linked in links.items():
                setattr(instance, name, linked)
            if passwords:
                await asyncio.to_thread(
                    apply_password_fields, admin, instance, passwords
                )
            _stamp_audit(instance, auth_backend.principal_id(principal), creating=False)
            return await repository.update(instance)

        if not errors:
            try:
                await _write_in_scope(admin, db_session, principal, _save)
            except _EditConflictError:
                await db_session.rollback()
                await _reload_expired(db_session, principal, instance)
                form_error = _t("error.edit_conflict")
                version_token = _version_token(admin, instance)
                status_code = status.HTTP_409_CONFLICT
            except AppException as exc:
                form_error = exc.message
                await _reload_expired(db_session, principal)
            except _RowOutOfScopeError:
                form_error = _t("error.out_of_scope")
                await _reload_expired(db_session, principal)
            else:
                return RedirectResponse(
                    url=f"{prefix}/m/{slug}/{identity}",
                    status_code=status.HTTP_303_SEE_OTHER,
                )
        await _discard_uploads(admin, uploaded)
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "edit",
                "identity": identity,
                "form_fields": await _form_fields(
                    admin,
                    db_session,
                    principal,
                    submitted=form,
                    errors=errors,
                    only=editable,
                    with_m2m=True,
                    m2m_locked=admin.readonly_field_names_for(instance),
                ),
                "action_url": f"{prefix}/m/{slug}/{identity}/edit",
                "back_url": f"{prefix}/m/{slug}/{identity}",
                "form_error": form_error,
                "version_field": _VERSION_FIELD,
                "version_token": version_token,
            },
            status_code=status_code,
        )

    @router.post(
        "/m/{slug}/{identity}/inlines/{child_slug}", name="admin_inline_submit"
    )
    async def inline_submit(
        request: Request,
        slug: str,
        identity: str,
        child_slug: str,
        csrf_token: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Persist an editable inline formset in one transaction.

        Parses the ``row.<key>.<field>`` inputs posted from the parent's
        detail view: existing rows (key = child id) are updated, a blank
        row with any value becomes a new child (foreign key forced to the
        parent), and a checked ``__delete`` box removes an existing row
        (when the inline and child admin allow it). All child rows are
        scoped to this parent — a row whose foreign key doesn't match is
        ignored, never cross-edited.

        Args:
            request (Request): The inbound request.
            slug (str): The parent admin slug.
            identity (str): The parent identity value.
            child_slug (str): The child admin slug (the inline target).
            csrf_token (str): CSRF token from the form.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: Redirect to the parent detail on success; the
            re-rendered detail (``400``) with per-field errors otherwise.

        Notes:
            The parent foreign key is excluded from the parsed names and
            forced from the URL instead, so a crafted form can never
            re-point a child row at a different parent.

            The formset is held to the same permissions as the child's own
            routes: editing needs ``EDIT``, a filled-in new row needs the
            child admin's ``can_create`` and ``CREATE``, and a checked
            delete box (when the inline and child admin allow deletion)
            needs ``DELETE``. A submission asking for an action the
            principal lacks is refused with ``403`` before anything is
            written, rather than applied in part.

            Each existing row also goes through the child admin's
            ``validate_edit`` with the stored row and that row's posted
            ``{field: value}`` values, as on the child's own edit form and
            on bulk edit; a refusal re-renders the formset with ``400`` and
            writes nothing for that row. ``readonly_fields_for`` is still
            not applied here.

            Posted inputs are named ``row.<key>.<field>`` and grouped by
            row key before parsing. A new row whose every value is blank,
            apart from the boxes shown checked (:func:`checked_by_default`),
            is treated as an add row the user left untouched and skipped, so
            submitting the formset without filling the extra row does not
            create an empty child.
        """
        parent_admin = _require_admin(slug, lambda a: a.can_edit)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, parent_admin, AdminPermissionEnum.VIEW)
        _check_csrf(session, csrf_token)

        inline = next(
            (
                i
                for i in parent_admin.inlines
                if i.get_slug() == child_slug and i.editable
            ),
            None,
        )
        child_admin = site.get(child_slug)
        if inline is None or child_admin is None or not child_admin.can_edit:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "editable inline not found")
        await _require_access(principal, child_admin, AdminPermissionEnum.EDIT)

        parent = await _get_scoped(parent_admin, db_session, principal, identity)
        if parent is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        parent_id = getattr(parent, "id", None)

        form = await request.form()
        names = set(inline_editable_names(child_admin)) - {inline.fk_field}
        child_repo = child_admin.build_repository(db_session)
        actor_id = auth_backend.principal_id(principal)

        grouped: dict[str, dict[str, str]] = {}
        to_delete: set[str] = set()
        for full_key in form:
            if not full_key.startswith("row."):
                continue
            parts = full_key.split(".", 2)
            if len(parts) != 3:
                continue
            _, key, field_name = parts
            if field_name == "__delete":
                raw = str(form.get(full_key) or "").lower()
                if raw not in ("", "false", "off", "0", "no"):
                    to_delete.add(key)
                continue
            grouped.setdefault(key, {})[field_name] = str(form.get(full_key) or "")

        checked = checked_by_default(child_admin)
        adds = any(
            key.startswith("new") and not is_untouched(values, checked)
            for key, values in grouped.items()
        )
        if adds and not (
            child_admin.can_create
            and await _allows(principal, child_admin, AdminPermissionEnum.CREATE)
        ):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
        can_delete = inline.can_delete and child_admin.can_delete
        if to_delete and can_delete:
            await _require_access(principal, child_admin, AdminPermissionEnum.DELETE)
        error_rows: list[tuple[str, dict[str, str], dict[str, str]]] = []
        form_error: str | None = None
        child_scope = await child_admin.scope_for(principal)

        async def _owned(key: str) -> Any:
            """Return the child row for ``key`` if it belongs to the parent."""
            value = _identity_value(child_admin.model.id, key)
            if value is None:
                return None
            existing = await child_repo.get_or_none({"id": value}, where=child_scope)
            if existing is None:
                return None
            if getattr(existing, inline.fk_field, None) != parent_id:
                return None
            return existing

        for key, values in grouped.items():
            is_new = key.startswith("new")
            if not is_new and can_delete and key in to_delete:
                existing = await _owned(key)
                if existing is not None:
                    try:
                        await _delete_scoped(
                            child_admin, db_session, principal, existing
                        )
                    except _DeleteRefusedError as exc:
                        form_error = exc.text(site.locale)
                        error_rows.append((key, values, {}))
                continue
            if is_new and is_untouched(values, checked):
                continue
            data, errs = parse_submission(
                child_admin,
                values,
                only=names,
                creating=is_new,
                locale=site.locale,
            )
            current_row = None if is_new else await _owned(key)
            if not is_new and current_row is None:
                continue
            if current_row is not None and child_admin.validate_edit is not None:
                errs.update(child_admin.validate_edit(current_row, values))
            errs.update(
                await _fk_scope_errors(
                    child_admin, db_session, principal, data, current=current_row
                )
            )
            if errs:
                error_rows.append((key, values, errs))
                continue
            data[inline.fk_field] = parent_id
            try:
                if is_new:
                    child = child_admin.model(**data)
                    _stamp_audit(child, actor_id, creating=True)
                    await _write_in_scope(
                        child_admin,
                        db_session,
                        principal,
                        partial(child_repo.add, child),
                    )
                else:
                    existing = current_row
                    for field_name, value in data.items():
                        setattr(existing, field_name, value)
                    _stamp_audit(existing, actor_id, creating=False)
                    await _write_in_scope(
                        child_admin,
                        db_session,
                        principal,
                        partial(child_repo.update, existing),
                    )
            except AppException as exc:
                form_error = exc.message
                error_rows.append((key, values, {}))
            except _RowOutOfScopeError:
                form_error = _t("error.out_of_scope")
                error_rows.append((key, values, {}))

        if error_rows or form_error:
            await _reload_expired(db_session, principal, parent)
            return await _detail_response(
                request,
                parent_admin,
                slug,
                identity,
                parent,
                principal,
                session,
                db_session,
                inline_overrides={child_slug: error_rows},
                inline_error=form_error or _t("detail.inline_error"),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        return RedirectResponse(
            url=f"{prefix}/m/{slug}/{identity}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @router.post("/m/{slug}/{identity}/delete", name="admin_delete")
    async def delete_submit(
        request: Request,
        slug: str,
        identity: str,
        csrf_token: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Delete one row after CSRF validation.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The primary-key value from the URL.
            csrf_token (str): CSRF token from the form.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: Redirect to the list view. When another row still
            references this one, redirect back to its page with an error
            flash, or ``409`` for a JSON caller.

        Raises:
            HTTPException: ``404`` for unknown admin, disabled deletion,
                or a missing row.
        """
        admin = _require_admin(slug, lambda a: a.can_delete)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.DELETE)
        _check_csrf(session, csrf_token)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        try:
            deleted = await _delete_scoped(admin, db_session, principal, instance)
        except _DeleteRefusedError as exc:
            text = exc.text(site.locale)
            if wants_json(request):
                return refusal_json(text, deleted=0, refusals=[exc])
            query = urlencode({"flash": text, "flash_cat": "error"})
            return RedirectResponse(
                url=f"{prefix}/m/{slug}/{identity}?{query}",
                status_code=status.HTTP_303_SEE_OTHER,
            )
        if not deleted:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        return RedirectResponse(
            url=f"{prefix}/m/{slug}/",
            status_code=status.HTTP_303_SEE_OTHER,
        )


def install_restore_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the audit-restore route of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _row_session = ctx.row_session
    _form_fields = ctx.form_fields
    _get_scoped = ctx.get_scoped
    _load_m2m = ctx.load_m2m
    _m2m_targets = ctx.m2m_targets
    _render = ctx.render
    _require_access = ctx.require_access
    _require_admin = ctx.require_admin
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _t = ctx.t
    auth_backend = ctx.auth_backend
    prefix = ctx.prefix
    router = ctx.router

    @router.get("/m/{slug}/{identity}/restore/{entry_id}", name="admin_restore")
    async def restore_form(
        request: Request,
        slug: str,
        identity: str,
        entry_id: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Open the edit form pre-filled with what an audit entry replaced.

        Nothing is written here: the form posts to the ordinary edit
        submit, so the save goes through ``EDIT``, validation, the FK
        check, ``row_scope`` and the optimistic lock (the form carries the
        row's **current** version). That save writes
        no audit entry, like any other made in this form.
        A restored ``<select>`` value that is no longer among the options
        gets an option of its own, so the browser posts it and the save
        reports it instead of silently picking the first option. The
        ``m2m_fields`` multi-selects come with the row's current links, as on
        the edit form: the submit replaces the set, and leaving them out
        would unlink every visible row.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The row identity from the URL.
            entry_id (str): The audit entry's id.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The edit form.

        Raises:
            HTTPException: ``404`` when editing or the audit model is off,
                the row is missing or outside the scope, the entry is not
                an update of this row, or none of its fields can be
                restored; ``403`` when the policy denies ``EDIT``.
        """
        admin = _require_admin(slug, lambda a: a.can_edit and a.audit_model is not None)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.EDIT)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")
        audit_model = admin.audit_model
        assert audit_model is not None
        try:
            entry_uuid = UUID(entry_id)
        except ValueError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "entry not found") from exc
        entry = (
            await db_session.execute(
                select(audit_model).where(
                    audit_model.id == entry_uuid,
                    audit_model.entity == admin.model.__name__,
                    audit_model.entity_id == str(getattr(instance, "id", identity)),
                )
            )
        ).scalar_one_or_none()
        values = {} if entry is None else _restorable_values(admin, instance, entry)
        if entry is None or not values:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "entry not found")
        at = _localized(entry.created_at, admin.display_tzinfo)
        await _load_m2m(db_session, instance, await _m2m_targets(admin, principal))
        form_fields = await _form_fields(
            admin,
            db_session,
            principal,
            instance=_RestoredRow(instance, values),
            only=admin.editable_field_names(instance=instance),
            with_m2m=True,
            m2m_locked=admin.readonly_field_names_for(instance),
        )
        for form_field in form_fields:
            if form_field.name not in values or form_field.widget != "select":
                continue
            value = "" if form_field.value is None else str(form_field.value)
            if value and value not in {option for option, _ in form_field.options}:
                form_field.options = [*form_field.options, (value, value)]
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "edit",
                "identity": identity,
                "form_intro": _t(
                    "restore.intro",
                    at=at.strftime("%Y-%m-%d %H:%M")
                    if isinstance(at, datetime)
                    else str(at),
                    fields=", ".join(
                        admin.label_for(name, locale=ctx.site.locale) for name in values
                    ),
                ),
                "form_fields": form_fields,
                "action_url": f"{prefix}/m/{slug}/{identity}/edit",
                "back_url": f"{prefix}/m/{slug}/{identity}",
                "form_error": None,
                "version_field": _VERSION_FIELD,
                "version_token": _version_token(admin, instance),
            },
        )
