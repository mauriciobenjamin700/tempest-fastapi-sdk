"""Storage browser routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import (
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.permissions import (
    AdminSurfaceEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.admin.storage import (
    StorageBrowserError,
    StorageObjectMissingError,
    check_storage_key,
)
from tempest_fastapi_sdk.storage import object_download_response

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_storage_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the storage browser routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _check_csrf = ctx.check_csrf
    _db_session = ctx.db_session
    _render = ctx.render
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _t = ctx.t
    auth_backend = ctx.auth_backend
    prefix = ctx.prefix
    router = ctx.router
    storage = ctx.storage

    if storage is not None:
        _browser = storage
        storage_url = f"{prefix}/storage"

        def _storage_redirect(path: str, params: dict[str, str]) -> RedirectResponse:
            """Redirect back to a storage page carrying a flash message.

            Args:
                path (str): Path under ``{prefix}/storage``; ``""`` for the
                    listing, ``"/object"`` for an object page.
                params (dict[str, str]): Query parameters, ``flash`` and
                    ``flash_cat`` included.

            Returns:
                RedirectResponse: ``303`` to the page.
            """
            return RedirectResponse(
                f"{storage_url}{path}?{urlencode(params)}",
                status_code=status.HTTP_303_SEE_OTHER,
            )

        def _folder_of(key: str) -> str:
            """Return the folder holding ``key``.

            Args:
                key (str): Object key.

            Returns:
                str: ``""`` for the root, otherwise the folder with a
                trailing ``/``.
            """
            folder, _, _ = key.rpartition("/")
            return f"{folder}/" if folder else ""

        def _refuse_read_only() -> None:
            """Refuse a write on a read-only browser, after auth and CSRF.

            Every write route resolves the principal and compares the CSRF
            token first, so a revoked operator learns nothing from the
            response, then calls this before the store is touched.

            Raises:
                HTTPException: ``403`` when the browser is read-only.
            """
            if _browser.read_only:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN, "storage browser is read-only"
                )

        @router.get("/storage", response_class=HTMLResponse, name="admin_storage")
        async def storage_list(
            request: Request,
            prefix: str = "",
            page: int = 1,
            flash: str = "",
            flash_cat: str = "success",
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Render one folder of the bucket, with the upload form.

            Args:
                request (Request): The incoming request.
                prefix (str): Folder to list; ``""`` for the root.
                page (int): 1-based page of the folder.
                flash (str): Message from the write that redirected here.
                flash_cat (str): ``success`` or ``error``.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal the chrome renders.
                session (AdminSession): The validated session.

            Returns:
                Response: The listing page; ``400`` with the reason when
                ``prefix`` is not a valid folder.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            chrome: dict[str, Any] = {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "storage_url": storage_url,
                "browser": _browser,
                "flash": flash,
                "flash_cat": "error" if flash_cat == "error" else "success",
            }
            try:
                listing = await _browser.browse(prefix, page=page)
            except StorageBrowserError as exc:
                return _render(
                    request,
                    "storage.html",
                    {**chrome, "listing": None, "error": str(exc)},
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            return _render(request, "storage.html", {**chrome, "listing": listing})

        @router.get(
            "/storage/object",
            response_class=HTMLResponse,
            name="admin_storage_object",
        )
        async def storage_object(
            request: Request,
            key: str = "",
            flash: str = "",
            flash_cat: str = "success",
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Render one object: metadata, preview and the edit forms.

            Args:
                request (Request): The incoming request.
                key (str): Object key.
                flash (str): Message from the write that redirected here.
                flash_cat (str): ``success`` or ``error``.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal the chrome renders.
                session (AdminSession): The validated session.

            Returns:
                Response: The object page; ``404`` when it is not stored,
                ``400`` when the key is invalid.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            chrome: dict[str, Any] = {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "storage_url": storage_url,
                "browser": _browser,
                "flash": flash,
                "flash_cat": "error" if flash_cat == "error" else "success",
                "key": key,
            }
            try:
                view = await _browser.describe(key)
            except StorageObjectMissingError as exc:
                return _render(
                    request,
                    "storage_object.html",
                    {**chrome, "item": None, "error": str(exc)},
                    status_code=status.HTTP_404_NOT_FOUND,
                )
            except StorageBrowserError as exc:
                return _render(
                    request,
                    "storage_object.html",
                    {**chrome, "item": None, "error": str(exc)},
                    status_code=status.HTTP_400_BAD_REQUEST,
                )
            return _render(request, "storage_object.html", {**chrome, "item": view})

        @router.get("/storage/raw", name="admin_storage_raw")
        async def storage_raw(
            request: Request,
            key: str = "",
            download: bool = False,
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Stream an object's bytes, for the preview or a download.

            ``download=false`` asks for ``inline``, which
            :func:`~tempest_fastapi_sdk.storage.object_download_response`
            grants only to inline-safe types — HTML and SVG always arrive as
            attachments — and every response carries ``nosniff`` and a
            sandboxing CSP. ``Range`` is honoured, so audio and video seek.

            Args:
                request (Request): The incoming request.
                key (str): Object key.
                download (bool): Force ``attachment``.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: The bytes, ``private, no-store``.

            Raises:
                HTTPException: ``400`` for an invalid key, ``404`` when the
                    object is not stored.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            try:
                check_storage_key(key)
                if not await _browser.exists(key):
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "object not found")
            except StorageBrowserError as exc:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
            return await object_download_response(
                _browser.client,
                key,
                request=request,
                bucket=_browser.bucket,
                filename=key.rpartition("/")[2],
                as_attachment=download,
                cache_control="private, no-store",
            )

        @router.post("/storage/upload", name="admin_storage_upload")
        async def storage_upload(
            request: Request,
            file: UploadFile = File(...),
            prefix: str = Form(default=""),
            name: str = Form(default=""),
            overwrite: bool = Form(default=False),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Store an uploaded file in the current folder.

            Args:
                request (Request): The incoming request.
                file (UploadFile): The file.
                prefix (str): Folder to store it in.
                name (str): Name to store it under, which may hold ``/`` to
                    create sub-folders; empty keeps the file's own name.
                overwrite (bool): Replace an object already under that key.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect to the new object's page, or back to
                the folder with the reason it was refused.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            _check_csrf(session, csrf_token)
            _refuse_read_only()
            try:
                key = await _browser.upload(
                    prefix,
                    name.strip() or (file.filename or ""),
                    file.read,
                    content_type=file.content_type,
                    overwrite=overwrite,
                )
            except StorageBrowserError as exc:
                return _storage_redirect(
                    "",
                    {"prefix": prefix, "flash": str(exc), "flash_cat": "error"},
                )
            finally:
                await file.close()
            return _storage_redirect(
                "/object", {"key": key, "flash": _t("storage.flash.uploaded", key=key)}
            )

        @router.post("/storage/object/replace", name="admin_storage_replace")
        async def storage_replace(
            request: Request,
            file: UploadFile = File(...),
            key: str = Form(...),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Overwrite an object's content with an uploaded file.

            Args:
                request (Request): The incoming request.
                file (UploadFile): The new content.
                key (str): Object key.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect back to the object page with the
                outcome.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            _check_csrf(session, csrf_token)
            _refuse_read_only()
            try:
                await _browser.replace(
                    key,
                    file.read,
                    content_type=file.content_type,
                    filename=file.filename,
                )
            except StorageBrowserError as exc:
                return _storage_redirect(
                    "/object", {"key": key, "flash": str(exc), "flash_cat": "error"}
                )
            finally:
                await file.close()
            return _storage_redirect(
                "/object", {"key": key, "flash": _t("storage.flash.replaced", key=key)}
            )

        @router.post("/storage/object/edit", name="admin_storage_edit")
        async def storage_edit(
            request: Request,
            key: str = Form(...),
            text: str = Form(default=""),
            etag: str = Form(default=""),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Save the text editor back to the object.

            Args:
                request (Request): The incoming request.
                key (str): Object key.
                text (str): The edited content.
                etag (str): ETag the editor was opened at; a mismatch means
                    someone wrote in between and the save is refused.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect back to the object page with the
                outcome.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            _check_csrf(session, csrf_token)
            _refuse_read_only()
            try:
                await _browser.save_text(key, text, expected_etag=etag or None)
            except StorageBrowserError as exc:
                return _storage_redirect(
                    "/object", {"key": key, "flash": str(exc), "flash_cat": "error"}
                )
            return _storage_redirect(
                "/object", {"key": key, "flash": _t("storage.flash.saved", key=key)}
            )

        @router.post("/storage/object/rename", name="admin_storage_rename")
        async def storage_rename(
            request: Request,
            key: str = Form(...),
            new_key: str = Form(...),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Move an object to another key.

            Args:
                request (Request): The incoming request.
                key (str): Current key.
                new_key (str): Target key, folders included.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect to the moved object's page, or back to
                the current one with the reason it was refused.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            _check_csrf(session, csrf_token)
            _refuse_read_only()
            try:
                target = await _browser.rename(key, new_key)
            except StorageBrowserError as exc:
                return _storage_redirect(
                    "/object", {"key": key, "flash": str(exc), "flash_cat": "error"}
                )
            return _storage_redirect(
                "/object",
                {
                    "key": target,
                    "flash": _t("storage.flash.moved", key=key, target=target),
                },
            )

        @router.post("/storage/object/delete", name="admin_storage_delete")
        async def storage_delete(
            request: Request,
            key: str = Form(...),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Delete an object and return to its folder.

            Args:
                request (Request): The incoming request.
                key (str): Object key.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect to the holding folder with the outcome.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.STORAGE
            )
            _check_csrf(session, csrf_token)
            _refuse_read_only()
            try:
                await _browser.delete(key)
            except StorageBrowserError as exc:
                return _storage_redirect(
                    "",
                    {
                        "prefix": _folder_of(key),
                        "flash": str(exc),
                        "flash_cat": "error",
                    },
                )
            return _storage_redirect(
                "",
                {
                    "prefix": _folder_of(key),
                    "flash": _t("storage.flash.deleted", key=key),
                },
            )
