"""Create and spreadsheet-import routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import asyncio
import csv
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import (
    Depends,
    File,
    Form,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._form_defaults import checked_by_default
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _RowOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_records import (
    _FORMULA_CELLS_SHOWN,
    _discard_uploads,
    _save_uploads,
    _stamp_audit,
    _uploaded_keys,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.csv_import import (
    ADMIN_IMPORT_MAX_BYTES,
    ImportOutcome,
    ImportPayloadError,
    read_import_payload,
    run_import,
    sign_import_payload,
)
from tempest_fastapi_sdk.admin.forms import (
    apply_password_fields,
    parse_password_submission,
    parse_submission,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.admin.spreadsheet_io import (
    ADMIN_SPREADSHEET_EXTRA,
    ADMIN_XLSX_IMPORT_MAX_CELLS,
    ADMIN_XLSX_IMPORT_MAX_ROWS,
    ADMIN_XLSX_IMPORT_MAX_UNCOMPRESSED_BYTES,
    XLSX_MAX_COLUMNS,
    XlsxUncachedFormulaError,
    is_xlsx_upload,
    spreadsheet_available,
    xlsx_to_csv,
)
from tempest_fastapi_sdk.exceptions import (
    AppException,
)
from tempest_fastapi_sdk.spreadsheet.reader import SpreadsheetTooLargeError

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_create_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the create and spreadsheet-import routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _already_processed = ctx.already_processed
    _check_csrf = ctx.check_csrf
    _row_session = ctx.row_session
    _fk_scope_errors = ctx.fk_scope_errors
    _form_fields = ctx.form_fields
    _handler_form = ctx.handler_form
    _parse_m2m = ctx.parse_m2m
    _reload_expired = ctx.reload_expired
    _render = ctx.render
    _require_access = ctx.require_access
    _require_admin = ctx.require_admin
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _run_create_handler = ctx.run_create_handler
    _t = ctx.t
    _tn = ctx.tn
    _write_in_scope = ctx.write_in_scope
    auth_backend = ctx.auth_backend
    nonces = ctx.nonces
    prefix = ctx.prefix
    router = ctx.router
    secret_key = ctx.secret_key
    site = ctx.site

    @router.get("/m/{slug}/new", name="admin_create")
    async def create_form(
        request: Request,
        slug: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the create form for a registered admin.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The form template.

        Raises:
            HTTPException: ``404`` for unknown admin or when creation is
                disabled.

        Notes:
            Editable fields are pre-filled from the query string. That is
            what an inline "Add" link relies on to seed the parent foreign
            key, so only names in ``editable_field_names()`` are accepted —
            an arbitrary query parameter can never reach the form. A
            checkbox starts from its column default (:func:`checked_by_default`).
        """
        admin = _require_admin(slug, lambda a: a.creates)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        if admin.create_handler is not None:
            return await _handler_form(request, admin, session, principal, db_session)
        editable = set(admin.editable_field_names())
        prefill = checked_by_default(admin) | {
            key: value for key, value in request.query_params.items() if key in editable
        }
        return _render(
            request,
            "form.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "mode": "create",
                "form_fields": await _form_fields(
                    admin,
                    db_session,
                    principal,
                    submitted=prefill or None,
                    creating=True,
                    with_m2m=True,
                    m2m_locked=set(admin.readonly_fields),
                ),
                "action_url": f"{prefix}/m/{slug}/new",
                "back_url": f"{prefix}/m/{slug}/",
                "form_error": None,
            },
        )

    def _import_page(
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: Any,
        *,
        outcome: ImportOutcome | None = None,
        payload: str | None = None,
        form_error: str | None = None,
        status_code: int = status.HTTP_200_OK,
    ) -> HTMLResponse:
        """Render the import page: the upload form, and a preview when given.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The admin being imported into.
            session (AdminSession): The validated session.
            principal (Any): The signed-in admin.
            outcome (ImportOutcome | None): The rehearsal to preview.
            payload (str | None): The signed CSV the confirm form posts;
                ``None`` leaves the confirm button disabled.
            form_error (str | None): A message for the whole page.
            status_code (int): The response status.

        Returns:
            HTMLResponse: ``import.html``.
        """
        slug = admin.get_slug()
        return _render(
            request,
            "import.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "columns": admin.editable_field_names(creating=True),
                "action_url": f"{prefix}/m/{slug}/import",
                "confirm_url": f"{prefix}/m/{slug}/import/confirm",
                "back_url": f"{prefix}/m/{slug}/",
                "preview": outcome,
                "payload": payload,
                "submission_nonce": nonces.issue() if payload else None,
                "max_bytes": ADMIN_IMPORT_MAX_BYTES,
                "xlsx_available": spreadsheet_available(),
                "form_error": form_error,
            },
            status_code=status_code,
        )

    async def _import_pass(
        admin: AdminModel[Any],
        db_session: AsyncSession,
        principal: Any,
        text: str,
        *,
        commit: bool,
    ) -> ImportOutcome:
        """Run :func:`run_import` with the principal's scope and audit stamp.

        Args:
            admin (AdminModel[Any]): The admin being imported into.
            db_session (AsyncSession): The DB session.
            principal (Any): The signed-in admin.
            text (str): The decoded CSV.
            commit (bool): Whether to keep the rows when every one went in.

        Returns:
            ImportOutcome: What the pass found. The principal is reloaded
            afterwards, since the rollback that ends a rehearsal expires it.
        """
        actor_id = auth_backend.principal_id(principal)
        outcome = await run_import(
            admin,
            db_session,
            text,
            scope=await admin.scope_for(principal),
            prepare=partial(_stamp_audit, actor_id=actor_id, creating=True),
            commit=commit,
            locale=site.locale,
            check=partial(_fk_scope_errors, admin, db_session, principal),
        )
        await _reload_expired(db_session, principal)
        return outcome

    @router.get("/m/{slug}/import", name="admin_import")
    async def import_form(
        request: Request,
        slug: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the CSV import page for an admin.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The import template.

        Raises:
            HTTPException: ``404`` when the admin is unknown or import is
                disabled.
        """
        admin = _require_admin(slug, lambda a: a.can_import and a.can_create)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        return _import_page(request, admin, session, principal)

    @router.post("/m/{slug}/import", name="admin_import_submit")
    async def import_submit(
        request: Request,
        slug: str,
        csrf_token: str = Form(...),
        file: UploadFile = File(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Preview an uploaded CSV or ``.xlsx`` without writing anything.

        An ``.xlsx`` (named so, or opening as a ZIP) is read from its first
        tab and turned into CSV text first (:func:`xlsx_to_csv`); from there
        it is the CSV path, and the signed payload the confirm step posts is
        that CSV. The upload is capped at :data:`ADMIN_IMPORT_MAX_BYTES`, and
        so is the CSV it becomes, since that is what the signed field carries.
        Without the ``[spreadsheet]`` extra an ``.xlsx`` is refused with a
        message naming it.

        Every row is validated with the create form's rules and rehearsed
        inside a transaction that is rolled back (see :func:`run_import`),
        so the preview also shows what only the database or the
        ``row_scope`` would refuse. The page lists how many rows enter, a
        sample of them, and each refused row's number and field errors.
        The confirm button posts the CSV back signed; it is disabled while
        any row has an error or no row would enter.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            csrf_token (str): CSRF token from the form.
            file (UploadFile): The uploaded CSV file.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The import page with the preview (``200``), or
            with an error (``400``) when the file is larger than
            :data:`ADMIN_IMPORT_MAX_BYTES` or is not UTF-8 CSV.

        Raises:
            HTTPException: ``404`` when import is disabled; ``403`` on
                CSRF mismatch.

        Notes:
            Row numbering in the error report starts at 2 because row 1 is the
            CSV header, so the numbers line up with what the user sees in a
            spreadsheet.
        """
        admin = _require_admin(slug, lambda a: a.can_import and a.can_create)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        _check_csrf(session, csrf_token)
        raw = await file.read(ADMIN_IMPORT_MAX_BYTES + 1)
        if len(raw) > ADMIN_IMPORT_MAX_BYTES:
            return _import_page(
                request,
                admin,
                session,
                principal,
                form_error=_t(
                    "import.error.too_large", max_kib=ADMIN_IMPORT_MAX_BYTES // 1024
                ),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if is_xlsx_upload(file.filename, raw):
            if not spreadsheet_available():
                return _import_page(
                    request,
                    admin,
                    session,
                    principal,
                    form_error=_t(
                        "import.error.xlsx_extra", extra=ADMIN_SPREADSHEET_EXTRA
                    ),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            try:
                converted = await xlsx_to_csv(raw)
            except XlsxUncachedFormulaError as exc:
                shown = ", ".join(exc.cells[:_FORMULA_CELLS_SHOWN])
                if len(exc.cells) > _FORMULA_CELLS_SHOWN:
                    shown += ", …"
                return _import_page(
                    request,
                    admin,
                    session,
                    principal,
                    form_error=_t("import.error.xlsx_formula", cells=shown),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            except SpreadsheetTooLargeError:
                return _import_page(
                    request,
                    admin,
                    session,
                    principal,
                    form_error=_t(
                        "import.error.xlsx_too_large",
                        max_rows=ADMIN_XLSX_IMPORT_MAX_ROWS,
                        max_cells=ADMIN_XLSX_IMPORT_MAX_CELLS,
                        max_columns=XLSX_MAX_COLUMNS,
                        max_mib=ADMIN_XLSX_IMPORT_MAX_UNCOMPRESSED_BYTES
                        // (1024 * 1024),
                    ),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            except AppException:
                return _import_page(
                    request,
                    admin,
                    session,
                    principal,
                    form_error=_t("import.error.unreadable_xlsx"),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            if len(converted.encode("utf-8")) > ADMIN_IMPORT_MAX_BYTES:
                return _import_page(
                    request,
                    admin,
                    session,
                    principal,
                    form_error=_t(
                        "import.error.too_large",
                        max_kib=ADMIN_IMPORT_MAX_BYTES // 1024,
                    ),
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            raw = converted.encode("utf-8")
        try:
            text = raw.decode("utf-8-sig")
            outcome = await _import_pass(
                admin, db_session, principal, text, commit=False
            )
        except (UnicodeDecodeError, csv.Error):
            await _reload_expired(db_session, principal)
            return _import_page(
                request,
                admin,
                session,
                principal,
                form_error=_t("import.error.unreadable"),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        payload = (
            sign_import_payload(
                secret_key,
                slug=slug,
                principal_id=auth_backend.principal_id(principal),
                text=text,
            )
            if outcome.accepted and not outcome.errors
            else None
        )
        return _import_page(
            request, admin, session, principal, outcome=outcome, payload=payload
        )

    @router.post("/m/{slug}/import/confirm", name="admin_import_confirm")
    async def import_confirm(
        request: Request,
        slug: str,
        csrf_token: str = Form(...),
        payload: str = Form(...),
        submission_nonce: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Commit a previewed CSV, all rows or none.

        The CSV comes from the signed ``payload`` the preview rendered, so
        it is the file that was previewed; a payload signed for another
        model or operator, altered, or older than
        :data:`ADMIN_IMPORT_PREVIEW_MAX_AGE_SECONDS` is refused. The rows
        are then inserted again, for real, in one transaction: if any row
        is refused now (the table changed since the preview), nothing is
        committed and the preview comes back with the errors. The
        single-use nonce makes a reload of the answer a no-op.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            csrf_token (str): CSRF token from the form.
            payload (str): The signed CSV.
            submission_nonce (str): The preview's single-use nonce.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: A redirect to the list with the created count
            (``303``); the import page with the error (``400``) when the
            payload is refused or a row fails.

        Raises:
            HTTPException: ``404`` when import is disabled; ``403`` on
                CSRF mismatch.
        """
        admin = _require_admin(slug, lambda a: a.can_import and a.can_create)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        _check_csrf(session, csrf_token)
        try:
            text = read_import_payload(
                secret_key,
                payload,
                slug=slug,
                principal_id=auth_backend.principal_id(principal),
            )
        except ImportPayloadError:
            return _import_page(
                request,
                admin,
                session,
                principal,
                form_error=_t("import.error.payload"),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        if not await nonces.consume(session, submission_nonce):
            return _already_processed(slug)
        outcome = await _import_pass(admin, db_session, principal, text, commit=True)
        if not outcome.committed:
            return _import_page(
                request,
                admin,
                session,
                principal,
                outcome=outcome,
                form_error=_t("import.error.not_committed"),
                status_code=status.HTTP_400_BAD_REQUEST,
            )
        query = urlencode(
            {
                "flash": _tn("import.created", outcome.accepted),
                "flash_cat": "success",
            }
        )
        return RedirectResponse(
            url=f"{prefix}/m/{slug}/?{query}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    @router.post("/m/{slug}/new", name="admin_create_submit")
    async def create_submit(
        request: Request,
        slug: str,
        csrf_token: str = Form(...),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Validate + persist a new row from the create form.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            csrf_token (str): CSRF token from the form.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: Redirect to the new row's detail on success; the
            re-rendered form (``400``) on validation/integrity errors.
        """
        admin = _require_admin(slug, lambda a: a.creates)
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.CREATE)
        _check_csrf(session, csrf_token)
        form = await request.form()
        if admin.create_handler is not None:
            return await _run_create_handler(
                request, admin, session, principal, db_session, form
            )
        data, errors = parse_submission(admin, form, creating=True, locale=site.locale)
        errors.update(await _fk_scope_errors(admin, db_session, principal, data))
        errors.update(
            await _save_uploads(admin, form, data, creating=True, locale=site.locale)
        )
        uploaded = _uploaded_keys(admin, data)
        passwords, password_errors = parse_password_submission(
            admin,
            form,
            creating=True,
            locale=site.locale,
        )
        errors.update(password_errors)
        links, link_errors = await _parse_m2m(
            admin, db_session, principal, form, locked=set(admin.readonly_fields)
        )
        errors.update(link_errors)
        form_error: str | None = None
        if not errors:
            repository = admin.build_repository(db_session)
            instance = admin.model(**data)
            for name, linked in links.items():
                setattr(instance, name, linked)
            if passwords:
                await asyncio.to_thread(
                    apply_password_fields, admin, instance, passwords
                )
            _stamp_audit(instance, auth_backend.principal_id(principal), creating=True)
            try:
                saved = await _write_in_scope(
                    admin,
                    db_session,
                    principal,
                    partial(repository.add, instance),
                )
            except AppException as exc:
                form_error = exc.message
                await _reload_expired(db_session, principal)
            except _RowOutOfScopeError:
                form_error = _t("error.out_of_scope")
                await _reload_expired(db_session, principal)
            else:
                identity = getattr(saved, admin.identity_field)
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
                "mode": "create",
                "form_fields": await _form_fields(
                    admin,
                    db_session,
                    principal,
                    submitted=form,
                    errors=errors,
                    creating=True,
                    with_m2m=True,
                    m2m_locked=set(admin.readonly_fields),
                ),
                "action_url": f"{prefix}/m/{slug}/new",
                "back_url": f"{prefix}/m/{slug}/",
                "form_error": form_error,
            },
            status_code=status.HTTP_400_BAD_REQUEST,
        )
