"""Form, create-handler and custom-action helpers of the admin router context.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from collections.abc import Collection
from functools import partial
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlencode

from fastapi import (
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel as PydanticModel
from starlette.datastructures import FormData

from tempest_fastapi_sdk.admin._router_queries import (
    _CommittedOutOfScopeError,
    _RowOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_records import (
    _ACTION_INPUT_FIELD,
    _RestoredRow,
)
from tempest_fastapi_sdk.admin._router_relations import AdminRouterRelationsContext
from tempest_fastapi_sdk.admin.actions import (
    ActionHandler,
    AdminAction,
    AdminActionContext,
    AdminActionResult,
    SchemaActionHandler,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.forms import (
    FormField,
    build_form_fields,
    parse_schema_submission,
    schema_form_fields,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.db.enum_list import unreadable_lists
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.exceptions import (
    AppException,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class AdminRouterFormsContext(AdminRouterRelationsContext[PrincipalT]):
    """Form, create-handler and custom-action helpers of the admin router context."""

    async def handler_form(
        self,
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: PrincipalT,
        db_session: AsyncSession,
        *,
        submitted: Any | None = None,
        errors: dict[str, str] | None = None,
        form_error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the form of an admin's ``create_handler``.

        Every render carries a fresh single-use nonce, so a form re-rendered
        after an error can still be submitted once.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The admin, with ``create_handler`` set.
            session (AdminSession): The validated session.
            principal (PrincipalT): The signed-in admin.
            db_session (AsyncSession): The DB session, for autocomplete labels.
            submitted (Any | None): The submitted form on a re-render.
            errors (dict[str, str] | None): Field errors on a re-render.
            form_error (str | None): A message for the whole form.
            status_code (int): The response status.

        Returns:
            HTMLResponse: ``form.html`` with the schema's controls.
        """
        _decorate_autocomplete_fields = self.decorate_autocomplete_fields
        _render = self.render
        auth_backend = self.auth_backend
        nonces = self.nonces
        prefix = self.prefix
        handler = admin.create_handler
        assert handler is not None
        fields = schema_form_fields(
            handler.schema,
            autocomplete=set(admin.autocomplete_fields),
            submitted=submitted,
            errors=errors,
        )
        if admin.autocomplete_fields:
            await _decorate_autocomplete_fields(admin, fields, db_session, principal)
        slug = admin.get_slug()
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "create",
                "form_title": handler.label,
                "form_fields": fields,
                "action_url": f"{prefix}/m/{slug}/new",
                "back_url": f"{prefix}/m/{slug}/",
                "form_error": form_error or (errors or {}).get("__all__"),
                "submission_nonce": nonces.issue(),
            },
            status_code=status_code,
        )

    async def run_create_handler(
        self,
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: PrincipalT,
        db_session: AsyncSession,
        form: FormData,
    ) -> Response:
        """Validate a ``create_handler`` submission and run the handler.

        Order matters: the schema is validated first, and an invalid
        submission re-renders without spending the nonce. Only a valid one
        consumes it, right before the handler runs, so a reload of the
        answer is refused while a corrected resubmission is not. An
        ``AppException`` from the handler rolls the session back, reloads
        the principal (the rollback expires it) and re-renders with the
        message and what was typed.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The admin, with ``create_handler`` set.
            session (AdminSession): The validated session.
            principal (PrincipalT): The signed-in admin.
            db_session (AsyncSession): The DB session.
            form (FormData): The submitted form.

        Returns:
            Response: The secrets page (``200``), a redirect to the list
            (``303``, with the flash when the handler returned a message),
            or the re-rendered form (``400``).

        Raises:
            HTTPException: ``400`` when the form carries no nonce.
        """
        _already_processed = self.already_processed
        _fk_scope_errors = self.fk_scope_errors
        _handler_form = self.handler_form
        _inserts_in_scope = self.inserts_in_scope
        _reload_expired = self.reload_expired
        _secrets_response = self.secrets_response
        _t = self.t
        nonces = self.nonces
        prefix = self.prefix
        handler = admin.create_handler
        assert handler is not None
        data, errors = parse_schema_submission(handler.schema, form)
        if data is not None:
            errors = await _fk_scope_errors(
                admin, db_session, principal, data.model_dump()
            )
            if errors:
                data = None
        if data is None:
            return await _handler_form(
                request,
                admin,
                session,
                principal,
                db_session,
                submitted=form,
                errors=errors,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        nonce = form.get("submission_nonce")
        if not isinstance(nonce, str) or not nonce:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "missing submission nonce")
        slug = admin.get_slug()
        if not await nonces.consume(session, nonce):
            return _already_processed(slug)
        context = AdminActionContext(
            ids=[],
            repository=admin.build_repository(db_session),
            db_session=db_session,
            request=request,
            session=session,
            principal=principal,
        )
        try:
            with unreadable_lists(keep=False):
                result = await _inserts_in_scope(
                    admin,
                    db_session,
                    principal,
                    partial(handler.handler, data, context),
                )
        except (AppException, _RowOutOfScopeError, _CommittedOutOfScopeError) as exc:
            await db_session.rollback()
            await _reload_expired(db_session, principal)
            if isinstance(exc, AppException):
                message = exc.message
            elif isinstance(exc, _CommittedOutOfScopeError):
                message = _t("error.out_of_scope_committed")
            else:
                message = _t("error.out_of_scope")
            return await _handler_form(
                request,
                admin,
                session,
                principal,
                db_session,
                submitted=form,
                form_error=message,
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if result is not None and result.secrets:
            await db_session.commit()
            return _secrets_response(
                request, admin, session, principal, result, reload_safe=True
            )
        await db_session.commit()
        url = f"{prefix}/m/{slug}/"
        if result is not None:
            url += "?" + urlencode(
                {"flash": result.message, "flash_cat": result.category}
            )
        return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)

    async def custom_action_form(
        self,
        request: Request,
        admin: AdminModel[Any],
        action: AdminAction,
        session: AdminSession,
        principal: PrincipalT,
        db_session: AsyncSession,
        ids: list[str],
        *,
        submitted: Any | None = None,
        errors: dict[str, str] | None = None,
        form_error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the input form of a custom action declared with ``schema``.

        The form posts back to the bulk route with the action, the selected
        ids and an ``action_input`` marker in hidden fields, plus a fresh
        single-use nonce.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The model the action runs on.
            action (AdminAction): The action, with ``schema`` set.
            session (AdminSession): The validated session.
            principal (PrincipalT): The signed-in admin.
            db_session (AsyncSession): The DB session, for autocomplete labels.
            ids (list[str]): The selected ids, as the list submitted them.
            submitted (Any | None): The submitted form on a re-render.
            errors (dict[str, str] | None): Field errors on a re-render.
            form_error (str | None): A message for the whole form.
            status_code (int): The response status.

        Returns:
            HTMLResponse: ``form.html`` with the schema's controls.
        """
        _decorate_autocomplete_fields = self.decorate_autocomplete_fields
        _render = self.render
        _tn = self.tn
        auth_backend = self.auth_backend
        nonces = self.nonces
        prefix = self.prefix
        assert action.schema is not None
        fields = schema_form_fields(
            action.schema,
            autocomplete=set(admin.autocomplete_fields),
            submitted=submitted,
            errors=errors,
        )
        if admin.autocomplete_fields:
            await _decorate_autocomplete_fields(admin, fields, db_session, principal)
        slug = admin.get_slug()
        hidden: list[tuple[str, str]] = [
            ("action", f"custom:{action.name}"),
            (_ACTION_INPUT_FIELD, "1"),
            *(("ids", row_id) for row_id in ids),
        ]
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "action",
                "form_title": action.label,
                "form_intro": _tn("action.rows_selected", len(ids)),
                "form_fields": fields,
                "hidden_inputs": hidden,
                "submit_label": action.label,
                "action_url": f"{prefix}/m/{slug}/bulk",
                "back_url": f"{prefix}/m/{slug}/",
                "form_error": form_error or (errors or {}).get("__all__"),
                "submission_nonce": nonces.issue(),
            },
            status_code=status_code,
        )

    async def call_custom_action(
        self,
        action: AdminAction,
        data: PydanticModel | None,
        context: AdminActionContext,
        db_session: AsyncSession,
    ) -> AdminActionResult | None:
        """Run a custom action and commit what it left in the session.

        The session is committed when the handler returns, with or without
        ``secrets`` in the result, and rolled back when it raises, so an
        action that only changes rows through ``ctx.db_session`` or
        ``ctx.repository`` is persisted like a ``create_handler``.

        Args:
            action (AdminAction): The action.
            data (PydanticModel | None): The validated input, for an action
                with ``schema``; ignored otherwise.
            context (AdminActionContext): The selection and the session.
            db_session (AsyncSession): The request session.

        Returns:
            AdminActionResult | None: What the handler returned.

        Raises:
            BaseException: Whatever the handler raised, after the rollback.
        """
        try:
            if action.schema is None:
                plain = cast("ActionHandler", action.handler)
                with unreadable_lists(keep=False):
                    result = await plain(context)
            else:
                with_input = cast("SchemaActionHandler", action.handler)
                with unreadable_lists(keep=False):
                    result = await with_input(data, context)
        except BaseException:
            await db_session.rollback()
            raise
        await db_session.commit()
        return result

    async def form_fields(
        self,
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: PrincipalT,
        *,
        instance: BaseModel | _RestoredRow | None = None,
        submitted: Any | None = None,
        errors: Any | None = None,
        creating: bool = False,
        only: Collection[str] | None = None,
        with_m2m: bool = False,
        m2m_locked: Collection[str] = (),
    ) -> list[FormField]:
        """Resolve FK options then build the form-field descriptors.

        Args:
            admin (AdminModel[Any]): The admin being rendered.
            db_session (AsyncSession): The DB session.
            principal (PrincipalT): The signed-in admin principal (FK options
                and autocomplete labels need ``VIEW`` on the referenced
                admin).
            instance (BaseModel | _RestoredRow | None): Row being edited, or
                the audit snapshot the restore form pre-fills from.
            submitted (Any | None): Rejected submission to re-render.
            errors (Any | None): Per-field error messages.
            creating (bool): Whether this is the create form.
            only (Collection[str] | None): Restrict to these fields — the
                edit form passes the row's
                :meth:`AdminModel.editable_field_names`, which honours
                ``readonly_fields_for``.
            with_m2m (bool): Append the ``m2m_fields`` multi-selects
                (:func:`_m2m_form_fields`); ``instance`` must then have its
                collections loaded.
            m2m_locked (Collection[str]): Many-to-many fields locked for this
                form, left out of it.

        Returns:
            list[FormField]: The form-field descriptors.

        Notes:
            A foreign-key ``<select>`` whose current value is not among its
            options — a row outside the target's ``row_scope``, or past
            ``FK_OPTION_CAP`` — gets one extra option carrying that value,
            labelled with the id alone. Without it the browser would post
            the blank or the first option and the save would rewrite the
            reference silently; the id is already in the form, so the
            label tells nothing new.
        """
        _decorate_autocomplete_fields = self.decorate_autocomplete_fields
        _m2m_form_fields = self.m2m_form_fields
        _resolve_fk_options = self.resolve_fk_options
        fk_options = await _resolve_fk_options(admin, db_session, principal)
        fields = build_form_fields(
            admin,
            instance=instance,
            submitted=submitted,
            errors=errors,
            fk_options=fk_options,
            creating=creating,
            only=only,
            locale=self.site.locale,
        )
        for form_field in fields:
            options = fk_options.get(form_field.name)
            value = "" if form_field.value is None else str(form_field.value)
            if options is not None and value and value not in {v for v, _ in options}:
                form_field.options = [*form_field.options, (value, value)]
        if admin.autocomplete_fields:
            await _decorate_autocomplete_fields(admin, fields, db_session, principal)
        if with_m2m and admin.m2m_fields:
            fields.extend(
                await _m2m_form_fields(
                    admin,
                    db_session,
                    principal,
                    instance=instance,
                    submitted=submitted,
                    errors=errors,
                    locked=m2m_locked,
                )
            )
        return fields
