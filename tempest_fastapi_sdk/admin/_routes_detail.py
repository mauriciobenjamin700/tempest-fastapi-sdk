"""Detail, upload-download and autocomplete routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import (
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import or_, select

from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_records import (
    _AUTOCOMPLETE_LIMIT,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.forms import (
    fk_fields,
    fk_label,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.db.expressions import escape_like
from tempest_fastapi_sdk.exceptions import (
    PresignedUrlUnsupportedException,
)
from tempest_fastapi_sdk.utils.storage_backends import (
    LocalUploadStorage,
    SupportsWebViewLink,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_detail_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the detail, upload-download and autocomplete routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _row_session = ctx.row_session
    _detail_response = ctx.detail_response
    _get_scoped = ctx.get_scoped
    _require_access = ctx.require_access
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    router = ctx.router
    site = ctx.site
    templates = ctx.templates

    @router.get("/m/{slug}/{identity}/upload/{field}", name="admin_upload_download")
    async def upload_download(
        request: Request,
        slug: str,
        identity: str,
        field: str,
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Download the file an upload field of one row points at.

        A backend that mints a temporary URL (S3) answers a redirect to
        it. A backend with no presigned URL — ``presigned_url`` returned
        ``None`` or raised
        :class:`~tempest_fastapi_sdk.exceptions.PresignedUrlUnsupportedException`
        — but a permanent link
        (:class:`~tempest_fastapi_sdk.utils.SupportsWebViewLink`, such as
        the Google Drive backend) answers a redirect to that link, which
        opens only for someone the store authorizes.
        :class:`~tempest_fastapi_sdk.utils.LocalUploadStorage` streams the
        file from disk as an attachment, with ``nosniff``.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The primary-key value from the URL.
            field (str): An ``upload_fields`` column.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: The redirect or the file.

        Raises:
            HTTPException: ``404`` for an unknown admin, row or field, a row
                with no file, or a backend that can serve neither.
        """
        admin = site.get(slug)
        if admin is None or field not in admin.upload_fields:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown upload field")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)
        instance = await _get_scoped(admin, db_session, principal, identity)
        key = None if instance is None else getattr(instance, field, None)
        if not key:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no file")
        storage = admin.upload_storage
        assert storage is not None, "upload_fields require upload_storage"
        try:
            url = await storage.presigned_url(key)
        except PresignedUrlUnsupportedException:
            url = None
        if not url and isinstance(storage, SupportsWebViewLink):
            url = await storage.web_view_link(key)
        if url:
            return RedirectResponse(url=url, status_code=status.HTTP_303_SEE_OTHER)
        if isinstance(storage, LocalUploadStorage):
            path = storage.local_path(key)
            if path.is_file():
                return FileResponse(
                    path,
                    filename=path.name,
                    headers={"X-Content-Type-Options": "nosniff"},
                )
        raise HTTPException(status.HTTP_404_NOT_FOUND, "file not available")

    @router.get("/m/{slug}/{identity}", name="admin_detail")
    async def detail_view(
        request: Request,
        slug: str,
        identity: str,
        flash: str = "",
        flash_cat: str = "success",
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the detail (read-only) view for one row.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            identity (str): The primary-key value from the URL.
            flash (str): One-off message, such as a refused delete.
            flash_cat (str): The message's category.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The detail template.
        """
        admin = site.get(slug)
        if admin is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown admin")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)
        instance = await _get_scoped(admin, db_session, principal, identity)
        if instance is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "record not found")

        return await _detail_response(
            request,
            admin,
            slug,
            identity,
            instance,
            principal,
            session,
            db_session,
            flash=flash,
            flash_cat=flash_cat,
        )

    @router.get("/m/{slug}/autocomplete/{field}", name="admin_autocomplete")
    async def autocomplete(
        request: Request,
        slug: str,
        field: str,
        q: str = Query(default=""),
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Return matching related rows for an autocomplete FK field.

        Backs the HTMX search box: given a query ``q``, searches the
        referenced admin's ``search_fields`` (ILIKE, ORed) and returns an
        ``<li>`` fragment of up to ``_AUTOCOMPLETE_LIMIT`` ``(id, label)``
        options.

        Answers ``403`` unless the principal may ``VIEW`` both the admin
        being edited and the referenced one: the options are rows of the
        referenced model, so a search here is a read of it.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug being edited.
            field (str): The autocomplete FK column key.
            q (str): The search term.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The options fragment (``autocomplete.html``).
        """
        admin = site.get(slug)
        if admin is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown admin")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)
        if field not in admin.autocomplete_fields:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, "field is not an autocomplete field"
            )
        table = fk_fields(admin).get(field)
        referenced = site.get(table) if table else None
        if referenced is not None:
            await _require_access(principal, referenced, AdminPermissionEnum.VIEW)
        results: list[tuple[str, str]] = []
        if referenced is not None:
            ref_model = referenced.model
            stmt = select(ref_model)
            term = q.strip()
            if term:
                conditions = []
                for search_field in referenced.search_fields:
                    column = getattr(ref_model, search_field, None)
                    if column is not None:
                        conditions.append(
                            column.ilike(f"%{escape_like(term)}%", escape="\\")
                        )
                if conditions:
                    stmt = stmt.where(or_(*conditions))
            scope = await referenced.scope_for(principal)
            if scope is not None:
                stmt = stmt.where(scope)
            stmt = stmt.limit(_AUTOCOMPLETE_LIMIT)
            rows = (await db_session.execute(stmt)).scalars().all()
            results = [(str(row.id), fk_label(referenced, row)) for row in rows]
        return templates.TemplateResponse(
            request,
            "autocomplete.html",
            {"results": results},
        )
