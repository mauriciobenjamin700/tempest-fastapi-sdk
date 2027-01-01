"""Bulk-action route of the admin model lists.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import contextlib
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
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk.admin._delete_refusal import (
    _DeleteRefusedError,
    bulk_refusal_text,
    refusal_json,
    refusing_referenced,
    wants_json,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _identity_value,
    _RowOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_records import (
    _ACTION_INPUT_FIELD,
    _BULK_EDIT_ACTION,
    _BULK_FIELD,
    _BULK_INPUT_FIELD,
)
from tempest_fastapi_sdk.admin.actions import (
    AdminAction,
    AdminActionContext,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.forms import (
    FormField,
    parse_schema_submission,
    parse_submission,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.db.audit import (
    snapshot_model,
)
from tempest_fastapi_sdk.db.transaction import transaction
from tempest_fastapi_sdk.exceptions import (
    AppException,
)

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement
    from sqlalchemy.engine import CursorResult
    from sqlalchemy.ext.asyncio import AsyncSession


def install_bulk_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the bulk-action route of the admin model lists.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _allows_custom_action = ctx.allows_custom_action
    _already_processed = ctx.already_processed
    _call_custom_action = ctx.call_custom_action
    _check_csrf = ctx.check_csrf
    _custom_action_form = ctx.custom_action_form
    _row_session = ctx.row_session
    _fk_scope_errors = ctx.fk_scope_errors
    _form_fields = ctx.form_fields
    _reload_expired = ctx.reload_expired
    _render = ctx.render
    _require_access = ctx.require_access
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _secrets_response = ctx.secrets_response
    _t = ctx.t
    _tn = ctx.tn
    _toggle_in_scope = ctx.toggle_in_scope
    auth_backend = ctx.auth_backend
    nonces = ctx.nonces
    prefix = ctx.prefix
    router = ctx.router
    site = ctx.site

    async def _bulk_edit_form(
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: Any,
        db_session: AsyncSession,
        raw_ids: list[str],
        field: str | None,
        *,
        submitted: Any | None = None,
        errors: dict[str, str] | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render a step of the bulk "Edit field" form.

        Without ``field`` it asks which column to set; with it, the column's
        own widget (the edit form's, FK select and autocomplete included).
        Both post back to the bulk route with the selection in hidden
        fields; the value step carries a fresh single-use nonce.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The admin being edited.
            session (AdminSession): The validated session.
            principal (Any): The signed-in admin.
            db_session (AsyncSession): The DB session.
            raw_ids (list[str]): The selected ids the principal reaches.
            field (str | None): The chosen column, or ``None``.
            submitted (Any | None): The submitted form on a re-render.
            errors (dict[str, str] | None): Field errors on a re-render.
            status_code (int): The response status.

        Returns:
            HTMLResponse: ``form.html``.
        """
        slug = admin.get_slug()
        hidden: list[tuple[str, str]] = [
            ("action", _BULK_EDIT_ACTION),
            *(("ids", row_id) for row_id in raw_ids),
        ]
        if field is None:
            fields: list[FormField] = [
                FormField(
                    name=_BULK_FIELD,
                    label=_t("bulk_edit.field"),
                    widget="select",
                    required=True,
                    options=[
                        (name, admin.label_for(name, locale=site.locale))
                        for name in admin.bulk_edit_fields
                    ],
                )
            ]
            submit_label = _t("bulk_edit.next")
            nonce = None
        else:
            hidden.extend([(_BULK_FIELD, field), (_BULK_INPUT_FIELD, "1")])
            fields = await _form_fields(
                admin,
                db_session,
                principal,
                submitted=submitted,
                errors=errors,
                only=[field],
            )
            submit_label = _t("bulk_edit.apply")
            nonce = nonces.issue()
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "action",
                "form_title": _t("bulk_edit.title"),
                "form_intro": _tn("action.rows_selected", len(raw_ids)),
                "form_fields": fields,
                "hidden_inputs": hidden,
                "submit_label": submit_label,
                "action_url": f"{prefix}/m/{slug}/bulk",
                "back_url": f"{prefix}/m/{slug}/",
                "form_error": (errors or {}).get("__all__"),
                "submission_nonce": nonce,
            },
            status_code=status_code,
        )

    async def _bulk_edit(
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: Any,
        db_session: AsyncSession,
        form: Any,
        raw_ids: list[str],
        scope: ColumnElement[bool] | None,
    ) -> Response:
        """Run the bulk "Edit field" flow on the selected rows.

        Three posts to the bulk route: which column (skipped when
        ``bulk_edit_fields`` names one), its value, then the write. The value
        is parsed with the edit form's rules (``parse_submission``,
        ``choices``), its foreign key checked against the target's scope,
        ``validate_edit`` asked for every row and a column that
        ``readonly_fields_for`` locks on any selected row refuses the whole
        edit. The write is one ``UPDATE ... WHERE id IN (...) AND <scope>``
        inside a transaction; when the new value leaves fewer rows in the
        scope than it touched, everything is rolled back. With
        ``audit_model`` each row gets an ``update`` entry with its diff, in
        the same transaction. ``updated_at`` moves, so an edit form opened
        before reports the conflict.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The admin being edited.
            session (AdminSession): The validated session.
            principal (Any): The signed-in admin.
            db_session (AsyncSession): The DB session.
            form (Any): The submitted form.
            raw_ids (list[str]): The selected ids the principal reaches.
            scope (ColumnElement[bool] | None): The principal's scope.

        Returns:
            Response: A form step (``200``, ``400`` on invalid input), or a
            redirect to the list with the outcome.

        Raises:
            HTTPException: ``400`` when bulk edit is off for the admin, or
                the value step carries no nonce.
        """
        if not admin.can_edit or not admin.bulk_edit_fields:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "bulk edit disabled")
        slug = admin.get_slug()
        redirect_url = f"{prefix}/m/{slug}/"
        if not raw_ids:
            return RedirectResponse(redirect_url, status_code=status.HTTP_303_SEE_OTHER)
        chosen = form.get(_BULK_FIELD)
        if len(admin.bulk_edit_fields) == 1:
            chosen = admin.bulk_edit_fields[0]
        if not isinstance(chosen, str) or chosen not in admin.bulk_edit_fields:
            return await _bulk_edit_form(
                request, admin, session, principal, db_session, raw_ids, None
            )
        if form.get(_BULK_INPUT_FIELD) != "1":
            return await _bulk_edit_form(
                request, admin, session, principal, db_session, raw_ids, chosen
            )
        ids = [
            value
            for value in (_identity_value(admin.model.id, raw) for raw in raw_ids)
            if value is not None
        ]
        repository = admin.build_repository(db_session)
        rows = await repository.list({"id": ids}, where=scope)
        data, errors = parse_submission(admin, form, only=[chosen], locale=site.locale)
        if not errors and chosen not in data:
            errors[chosen] = _t("form.error.required")
        if not errors:
            errors.update(await _fk_scope_errors(admin, db_session, principal, data))
        if not errors:
            locked = sum(
                1 for row in rows if chosen in admin.readonly_field_names_for(row)
            )
            if locked:
                errors[chosen] = _tn("bulk_edit.error.locked", locked)
        if not errors and admin.validate_edit is not None:
            for row in rows:
                refused = admin.validate_edit(row, form)
                if refused:
                    errors.update(refused)
                    break
        if errors:
            return await _bulk_edit_form(
                request,
                admin,
                session,
                principal,
                db_session,
                raw_ids,
                chosen,
                submitted=form,
                errors=errors,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        nonce = form.get("submission_nonce")
        if not isinstance(nonce, str) or not nonce:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "missing submission nonce")
        if not await nonces.consume(session, nonce):
            return _already_processed(slug)
        values: dict[str, Any] = {chosen: data[chosen]}
        actor_id = auth_backend.principal_id(principal)
        if "updated_by" in admin.column_names():
            with contextlib.suppress(ValueError, TypeError):
                values["updated_by"] = UUID(actor_id)
        row_ids = [row.id for row in rows]
        audit_model = admin.audit_model
        before = (
            {row.id: snapshot_model(row) for row in rows}
            if audit_model is not None
            else {}
        )
        label = admin.label_for(chosen, locale=site.locale)
        try:
            async with transaction(db_session):
                stmt = (
                    sa_update(admin.model)
                    .where(admin.model.id.in_(row_ids))
                    .values(**values)
                    .execution_options(synchronize_session=False)
                )
                if scope is not None:
                    stmt = stmt.where(scope)
                result = await db_session.execute(stmt)
                touched = cast("CursorResult[Any]", result).rowcount or 0
                if scope is not None:
                    still = await repository.count({"id": row_ids}, where=scope)
                    if still < touched:
                        raise _RowOutOfScopeError
                if audit_model is not None:
                    for row in rows:
                        await db_session.refresh(row)
                        db_session.add(
                            audit_model.for_update(row, before[row.id], actor=actor_id)
                        )
        except _RowOutOfScopeError:
            flash, category = _t("error.out_of_scope"), "error"
        except IntegrityError:
            flash, category = _t("bulk_edit.error.conflict", field=label), "error"
        else:
            flash = _tn("bulk_edit.done", touched, field=label)
            category = "success"
        return RedirectResponse(
            url=f"{redirect_url}?{urlencode({'flash': flash, 'flash_cat': category})}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    async def _bulk_delete(
        admin: AdminModel[Any],
        db_session: AsyncSession,
        ids: list[Any],
        scope: ColumnElement[bool] | None,
    ) -> tuple[int, list[_DeleteRefusedError]]:
        """Delete the selected rows, leaving only the ones refused.

        The whole selection goes in one statement. When a row is still
        referenced that statement deletes nothing, and the rows are then
        deleted one by one, each in its own commit, through the same
        repository method: a deferred foreign key only refuses at ``COMMIT``,
        where a savepoint would not catch it.

        Args:
            admin (AdminModel[Any]): The rows' admin.
            db_session (AsyncSession): The DB session.
            ids (list[Any]): The selected primary keys.
            scope (ColumnElement[bool] | None): The principal's scope.

        Returns:
            tuple[int, list[_DeleteRefusedError]]: How many rows were deleted,
            and one refusal per row that stayed.
        """
        repository = admin.build_repository(db_session)

        async def _delete(keys: list[Any]) -> int:
            """Delete ``keys`` in one statement.

            Args:
                keys (list[Any]): Primary keys.

            Returns:
                int: How many rows were deleted.
            """
            async with refusing_referenced(db_session, admin.model):
                if scope is None:
                    return await repository.delete_batch(keys)
                return await repository.delete_many({"id": keys}, where=scope)

        try:
            return await _delete(ids), []
        except _DeleteRefusedError as exc:
            if len(ids) == 1:
                return 0, [exc]
        deleted = 0
        refusals: list[_DeleteRefusedError] = []
        for key in ids:
            try:
                deleted += await _delete([key])
            except _DeleteRefusedError as exc:
                refusals.append(exc)
        return deleted, refusals

    @router.post("/m/{slug}/bulk", name="admin_bulk")
    async def bulk_action(
        request: Request,
        slug: str,
        csrf_token: str = Form(...),
        action: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Apply a bulk action (delete / activate / deactivate) to rows.

        Args:
            request (Request): The inbound request (carries the
                repeated ``ids`` form field).
            slug (str): The admin slug.
            csrf_token (str): CSRF token from the form.
            action (str): One of ``delete`` / ``activate`` /
                ``deactivate``.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: Redirect back to the list view, a custom action's
            secrets page, or its input form (``200``, or ``400`` on an
            invalid submission or an ``AppException`` from the handler).

        Raises:
            HTTPException: ``404`` for unknown admin, ``403`` on CSRF
                mismatch or a denied action, ``400`` for an unknown /
                unpermitted action or an input form without a nonce.

        Notes:
            The permission needed depends on the action: ``delete`` removes
            rows and so requires ``DELETE``, activate / deactivate require
            ``EDIT``, and a custom action requires ``EDIT`` or, with an
            ``action_policy``, ``VIEW`` plus that policy's approval. A
            custom action is committed when its handler returns and rolled
            back when it raises. One declared with ``schema`` answers its
            input form on the first ``POST`` (no ``action_input`` marker)
            and runs only on a valid submission carrying a fresh nonce.
        """
        admin = site.get(slug)
        if admin is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown admin")
        principal = await _resolve_principal(request, db_session, session)
        custom: AdminAction | None = None
        if action.startswith("custom:"):
            custom = admin.get_action(action.removeprefix("custom:"))
            if custom is None:
                await _require_access(principal, admin, AdminPermissionEnum.EDIT)
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "unknown action")
            if not await _allows_custom_action(principal, admin, custom):
                raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
        else:
            needed = (
                AdminPermissionEnum.DELETE
                if action == "delete"
                else AdminPermissionEnum.EDIT
            )
            await _require_access(principal, admin, needed)
        _check_csrf(session, csrf_token)
        form = await request.form()
        coerced = [
            (str(raw), _identity_value(admin.model.id, str(raw)))
            for raw in form.getlist("ids")
        ]
        raw_ids = [raw for raw, value in coerced if value is not None]
        ids: list[Any] = [value for _raw, value in coerced if value is not None]
        scope = await admin.scope_for(principal)
        if scope is not None and ids:
            reachable = {
                str(row.id)
                for row in await admin.build_repository(db_session).list(
                    {"id": ids}, where=scope
                )
            }
            raw_ids = [
                raw
                for raw, value in zip(raw_ids, ids, strict=True)
                if str(value) in reachable
            ]
            ids = [value for value in ids if str(value) in reachable]
        redirect_url = f"{prefix}/m/{slug}/"
        if action == _BULK_EDIT_ACTION:
            return await _bulk_edit(
                request, admin, session, principal, db_session, form, raw_ids, scope
            )
        if ids and custom is not None:
            admin_action = custom
            data: Any = None
            if admin_action.schema is not None:
                if form.get(_ACTION_INPUT_FIELD) != "1":
                    return await _custom_action_form(
                        request,
                        admin,
                        admin_action,
                        session,
                        principal,
                        db_session,
                        raw_ids,
                    )
                data, errors = parse_schema_submission(admin_action.schema, form)
                if data is None:
                    return await _custom_action_form(
                        request,
                        admin,
                        admin_action,
                        session,
                        principal,
                        db_session,
                        raw_ids,
                        submitted=form,
                        errors=errors,
                        status_code=status.HTTP_400_BAD_REQUEST,
                    )
            nonce = form.get("submission_nonce")
            if admin_action.schema is not None and (
                not isinstance(nonce, str) or not nonce
            ):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, "missing submission nonce"
                )
            if isinstance(nonce, str) and not await nonces.consume(session, nonce):
                return _already_processed(slug)
            context = AdminActionContext(
                ids=ids,
                repository=admin.build_repository(db_session),
                db_session=db_session,
                request=request,
                session=session,
                principal=principal,
            )
            try:
                result = await _call_custom_action(
                    admin_action, data, context, db_session
                )
            except AppException as exc:
                if admin_action.schema is None:
                    raise
                await _reload_expired(db_session, principal)
                return await _custom_action_form(
                    request,
                    admin,
                    admin_action,
                    session,
                    principal,
                    db_session,
                    raw_ids,
                    submitted=form,
                    form_error=exc.message,
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            if result is not None and result.secrets:
                return _secrets_response(
                    request,
                    admin,
                    session,
                    principal,
                    result,
                    reload_safe=isinstance(nonce, str),
                )
            if result is not None:
                redirect_url += "?" + urlencode(
                    {"flash": result.message, "flash_cat": result.category}
                )
        elif ids:
            repository = admin.build_repository(db_session)
            if action == "delete":
                if not admin.can_delete:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "delete disabled")
                deleted, refusals = await _bulk_delete(admin, db_session, ids, scope)
                if refusals:
                    text = bulk_refusal_text(site.locale, deleted, refusals)
                    if wants_json(request):
                        return refusal_json(text, deleted=deleted, refusals=refusals)
                    redirect_url += "?" + urlencode(
                        {
                            "flash": text,
                            "flash_cat": "warning" if deleted else "error",
                        }
                    )
            elif action in ("activate", "deactivate"):
                if not admin.can_edit or not admin.can_toggle_active:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST, "activate/deactivate disabled"
                    )
                if scope is None:
                    await repository.bulk_update(
                        {"id": ids}, {"is_active": action == "activate"}
                    )
                elif not await _toggle_in_scope(
                    admin, db_session, ids, scope, active=action == "activate"
                ):
                    redirect_url += "?" + urlencode(
                        {"flash": _t("error.out_of_scope"), "flash_cat": "error"}
                    )
            else:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, "unknown action")
        return RedirectResponse(
            url=redirect_url,
            status_code=status.HTTP_303_SEE_OTHER,
        )
