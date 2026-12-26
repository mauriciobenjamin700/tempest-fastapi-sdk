"""Shared state and session, policy and rendering helpers of the admin router.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

import hmac
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, cast
from urllib.parse import urlencode

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import NoInspectionAvailable
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.admin._router_base import (
    _SCRIPTS_SUBPATH,
)
from tempest_fastapi_sdk.admin._router_records import (
    _bulk_actions,
)
from tempest_fastapi_sdk.admin.actions import (
    AdminAction,
    AdminActionResult,
)
from tempest_fastapi_sdk.admin.auth import AdminAuthBackend, PrincipalT
from tempest_fastapi_sdk.admin.config import AdminModel
from tempest_fastapi_sdk.admin.i18n import admin_plural, admin_text
from tempest_fastapi_sdk.admin.location_map import BRLocationMap
from tempest_fastapi_sdk.admin.permissions import (
    AdminAccessPolicy,
    AdminActionPolicy,
    AdminPermissionEnum,
    AdminSurfaceEnum,
    AdminSurfacePolicy,
)
from tempest_fastapi_sdk.admin.session import (
    AdminLoginCSRF,
    AdminSession,
    AdminSessionRevocations,
    AdminSubmissionNonces,
    SessionStore,
    admin_credential_digest,
)
from tempest_fastapi_sdk.admin.site import AdminSite
from tempest_fastapi_sdk.admin.sql_shell import (
    SqlShellService,
)
from tempest_fastapi_sdk.admin.storage import (
    StorageBrowserService,
)
from tempest_fastapi_sdk.admin.tasks import TaskPanelService
from tempest_fastapi_sdk.db.enum_list import unreadable_lists
from tempest_fastapi_sdk.db.model import BaseModel
from tempest_fastapi_sdk.utils._constant_time import constant_time_equal
from tempest_fastapi_sdk.utils.throttle import (
    AttemptThrottle,
)

if TYPE_CHECKING:
    from fastapi.templating import Jinja2Templates

    from tempest_fastapi_sdk.db.audit import BaseAuditLogModel
    from tempest_fastapi_sdk.utils.blocks import BlockRegistry


class AdminRouterContextBase(Generic[PrincipalT]):
    """State :func:`make_admin_router` shares with its route modules.

    Each helper that used to be a closure of ``make_admin_router`` is a
    method here; the route installers bind the ones they use to local
    names, so the route bodies read as they did inside the closure.
    """

    def __init__(
        self,
        *,
        db_session: Callable[[], AsyncGenerator[AsyncSession]],
        mounted_surfaces: tuple[AdminSurfaceEnum, ...],
        access_policy: AdminAccessPolicy | None,
        action_policy: AdminActionPolicy | None,
        auth_backend: AdminAuthBackend[PrincipalT],
        cookie_secure: bool,
        export_max_rows: int,
        log_dir: str | Path,
        login_csrf: AdminLoginCSRF,
        nonces: AdminSubmissionNonces,
        prefix: str,
        resolved_login_ip_throttle: AttemptThrottle | None,
        resolved_login_throttle: AttemptThrottle | None,
        resolved_mfa_throttle: AttemptThrottle,
        revocations: AdminSessionRevocations,
        router: APIRouter,
        search_results_per_model: int,
        secret_key: str,
        show_logs: bool,
        show_metrics: bool,
        site: AdminSite,
        sql_shell: SqlShellService | None,
        storage: StorageBrowserService | None,
        store: SessionStore,
        stylesheet_version: str,
        surface_policy: AdminSurfacePolicy | None,
        tasks: TaskPanelService[Any] | None,
        blocks: BlockRegistry | None = None,
        blocks_audit_model: type[BaseAuditLogModel] | None = None,
        templates: Jinja2Templates,
        trusted_ip_header: str | None,
    ) -> None:
        """Store the router configuration and the objects built from it.

        Args:
            db_session (Callable[[], AsyncGenerator[AsyncSession]]): The request-session
                dependency of ``db``.
            mounted_surfaces (tuple[AdminSurfaceEnum, ...]): Optional surfaces this
                router mounts.
            access_policy (AdminAccessPolicy | None): The ``access_policy`` argument of
                :func:`make_admin_router`.
            action_policy (AdminActionPolicy | None): The ``action_policy`` argument of
                :func:`make_admin_router`.
            auth_backend (AdminAuthBackend[PrincipalT]): The ``auth_backend``
                argument of :func:`make_admin_router`.
            cookie_secure (bool): The ``cookie_secure`` argument of
                :func:`make_admin_router`.
            export_max_rows (int): The ``export_max_rows`` argument of
                :func:`make_admin_router`.
            log_dir (str | Path): The ``log_dir`` argument of :func:`make_admin_router`.
            login_csrf (AdminLoginCSRF): Double-submit CSRF guard of the login form.
            nonces (AdminSubmissionNonces): Single-use tokens of the write forms.
            prefix (str): The ``prefix`` argument of :func:`make_admin_router`.
            resolved_login_ip_throttle (AttemptThrottle | None): Per-IP throttle of
                ``POST /login``.
            resolved_login_throttle (AttemptThrottle | None): Per-identifier throttle of
                ``POST /login``.
            resolved_mfa_throttle (AttemptThrottle): Throttle of ``POST /mfa``.
            revocations (AdminSessionRevocations): Sessions ended by ``POST /logout``.
            router (APIRouter): The router the routes are registered on.
            search_results_per_model (int): The ``search_results_per_model`` argument of
                :func:`make_admin_router`.
            secret_key (str): The ``secret_key`` argument of :func:`make_admin_router`.
            show_logs (bool): The ``show_logs`` argument of :func:`make_admin_router`.
            show_metrics (bool): The ``show_metrics`` argument of
                :func:`make_admin_router`.
            site (AdminSite): The ``site`` argument of :func:`make_admin_router`.
            sql_shell (SqlShellService | None): The ``sql_shell`` argument of
                :func:`make_admin_router`.
            storage (StorageBrowserService | None): The ``storage`` argument of
                :func:`make_admin_router`.
            store (SessionStore): Where admin sessions are kept.
            stylesheet_version (str): Digest appended to the stylesheet URL.
            surface_policy (AdminSurfacePolicy | None): The ``surface_policy`` argument
                of :func:`make_admin_router`.
            tasks (TaskPanelService[Any] | None): The ``tasks`` argument of
                :func:`make_admin_router`.
            blocks (BlockRegistry | None): The ``blocks`` argument of
                :func:`make_admin_router`.
            blocks_audit_model (type[BaseAuditLogModel] | None): The
                ``blocks_audit_model`` argument of :func:`make_admin_router`.
            templates (Jinja2Templates): The admin Jinja environment.
            trusted_ip_header (str | None): The ``trusted_ip_header`` argument of
                :func:`make_admin_router`.
        """
        self.db_session: Callable[[], AsyncGenerator[AsyncSession]] = db_session

        async def row_session(
            session: AsyncSession = Depends(db_session),
        ) -> AsyncGenerator[AsyncSession]:
            """Yield the request session to a route that shows model rows.

            While it is open, a list an ``EnumList`` column cannot convert
            is read as stored, so the page that fixes the row opens. The
            principal, custom actions and create handlers still read
            strictly (:func:`unreadable_lists`).

            Args:
                session (AsyncSession): The request session.

            Yields:
                AsyncSession: The same session.
            """
            with unreadable_lists(keep=True):
                yield session

        self.row_session: Callable[..., AsyncGenerator[AsyncSession]] = row_session
        self.mounted_surfaces: tuple[AdminSurfaceEnum, ...] = mounted_surfaces
        self.access_policy: AdminAccessPolicy | None = access_policy
        self.action_policy: AdminActionPolicy | None = action_policy
        self.auth_backend: AdminAuthBackend[PrincipalT] = auth_backend
        self.cookie_secure: bool = cookie_secure
        self.export_max_rows: int = export_max_rows
        self.log_dir: str | Path = log_dir
        self.login_csrf: AdminLoginCSRF = login_csrf
        self.nonces: AdminSubmissionNonces = nonces
        self.prefix: str = prefix
        self.resolved_login_ip_throttle: AttemptThrottle | None = (
            resolved_login_ip_throttle
        )
        self.resolved_login_throttle: AttemptThrottle | None = resolved_login_throttle
        self.resolved_mfa_throttle: AttemptThrottle = resolved_mfa_throttle
        self.revocations: AdminSessionRevocations = revocations
        self.router: APIRouter = router
        self.search_results_per_model: int = search_results_per_model
        self.secret_key: str = secret_key
        self.show_logs: bool = show_logs
        self.show_metrics: bool = show_metrics
        self.site: AdminSite = site
        self.sql_shell: SqlShellService | None = sql_shell
        self.storage: StorageBrowserService | None = storage
        self.store: SessionStore = store
        self.stylesheet_version: str = stylesheet_version
        self.surface_policy: AdminSurfacePolicy | None = surface_policy
        self.tasks: TaskPanelService[Any] | None = tasks
        self.blocks: BlockRegistry | None = blocks
        self.blocks_audit_model: type[BaseAuditLogModel] | None = blocks_audit_model
        self.templates: Jinja2Templates = templates
        self.trusted_ip_header: str | None = trusted_ip_header

    def t(self, key: str, /, **params: Any) -> str:
        """Return the catalog text for ``key`` in the site's locale.

        Args:
            key (str): The :mod:`~tempest_fastapi_sdk.admin.i18n` key.
            **params (Any): Values for the text's placeholders.

        Returns:
            str: The localized text.
        """
        site = self.site
        return admin_text(site.locale, key, **params)

    def tn(self, key: str, count: int, /, **params: Any) -> str:
        """Return the singular or plural catalog text for ``count``.

        Args:
            key (str): The catalog key without ``.one`` / ``.other``.
            count (int): The number the text describes.
            **params (Any): Further placeholder values.

        Returns:
            str: The localized text.
        """
        site = self.site
        return admin_plural(site.locale, key, count, **params)

    async def load_session(self, request: Request) -> AdminSession | None:
        """Load the request's session, treating a logged-out one as absent.

        Args:
            request (Request): The inbound request.

        Returns:
            AdminSession | None: The session, or ``None`` when the cookie
            is absent, invalid, or was ended by ``POST /logout``.
        """
        revocations = self.revocations
        store = self.store
        session = store.load(request)
        if session is None or await revocations.is_revoked(session):
            return None
        return session

    def credential_digest(self, principal: PrincipalT) -> str:
        """Return the digest of ``principal``'s credential to bind a session to.

        Args:
            principal (PrincipalT): The authenticated principal.

        Returns:
            str: :func:`admin_credential_digest` of the backend's
            fingerprint, ``""`` when the backend binds nothing.
        """
        auth_backend = self.auth_backend
        secret_key = self.secret_key
        return admin_credential_digest(
            secret_key, auth_backend.credential_fingerprint(principal)
        )

    def credential_matches(
        self, admin_session: AdminSession, principal: PrincipalT
    ) -> bool:
        """Whether the session was issued for the principal's current credential.

        Args:
            admin_session (AdminSession): The session from the cookie.
            principal (PrincipalT): The reloaded principal.

        Returns:
            bool: ``False`` once the credential changed after sign-in (or
            for a cookie issued before sessions carried the digest, when
            the backend binds one).
        """
        _credential_digest = self.credential_digest
        return hmac.compare_digest(
            admin_session.credential_digest, _credential_digest(principal)
        )

    async def require_session(self, request: Request) -> AdminSession:
        """Return the active session or redirect to login.

        Args:
            request (Request): The inbound request.

        Returns:
            AdminSession: The validated session payload.

        Raises:
            HTTPException: ``303`` redirect to ``/login`` when absent or
                logged out.
        """
        _load_session = self.load_session
        prefix = self.prefix
        session = await _load_session(request)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_303_SEE_OTHER,
                detail="login required",
                headers={"location": f"{prefix}/login"},
            )
        if session.mfa_pending:
            raise HTTPException(
                status_code=status.HTTP_303_SEE_OTHER,
                detail="mfa required",
                headers={"location": f"{prefix}/mfa"},
            )
        return session

    async def allows_surface(
        self, principal: PrincipalT, surface: AdminSurfaceEnum
    ) -> bool:
        """Return whether ``principal`` may open ``surface``.

        Args:
            principal (PrincipalT): The current admin principal.
            surface (AdminSurfaceEnum): The panel being opened.

        Returns:
            bool: ``True`` when permitted — always with neither policy
            configured, never with only ``access_policy`` configured, and
            whatever ``surface_policy`` answers when it is given.
        """
        access_policy = self.access_policy
        surface_policy = self.surface_policy
        if surface_policy is None:
            return access_policy is None
        result = surface_policy(principal, surface)
        if isinstance(result, bool):
            return result
        return bool(await result)

    async def resolve_principal(
        self,
        request: Request,
        db_session: AsyncSession,
        admin_session: AdminSession,
        *,
        surface: AdminSurfaceEnum | None = None,
    ) -> PrincipalT:
        """Reload the admin principal or redirect to login.

        Also records on ``request.state`` which of the mounted surfaces
        the principal may open, so :func:`_render` can drop the sidebar
        entries it would refuse.

        Args:
            request (Request): The inbound request.
            db_session (AsyncSession): The DB session.
            admin_session (AdminSession): The validated cookie.
            surface (AdminSurfaceEnum | None): The non-model panel this
                request serves, if any; the principal must be allowed it.

        Returns:
            PrincipalT: The reloaded principal.

        Raises:
            HTTPException: ``303`` redirect when the principal is gone or
                its credential changed after the session was issued;
                ``403`` when ``surface`` is given and denied.
        """
        _allows_surface = self.allows_surface
        _credential_matches = self.credential_matches
        _mounted_surfaces = self.mounted_surfaces
        _visible_maps = self.visible_maps
        _visible_nav = self.visible_nav
        auth_backend = self.auth_backend
        prefix = self.prefix
        with unreadable_lists(keep=False):
            principal = await auth_backend.load_principal(
                db_session, admin_session.principal_id
            )
        if principal is None or not _credential_matches(admin_session, principal):
            raise HTTPException(
                status_code=status.HTTP_303_SEE_OTHER,
                detail="login required",
                headers={"location": f"{prefix}/login"},
            )
        allowed: set[AdminSurfaceEnum] = set()
        for mounted in _mounted_surfaces:
            if await _allows_surface(principal, mounted):
                allowed.add(mounted)
        request.state.tempest_admin_surfaces = frozenset(allowed)
        request.state.tempest_admin_nav = await _visible_nav(principal)
        request.state.tempest_admin_search = any(
            entry["searchable"] for entry in request.state.tempest_admin_nav
        )
        request.state.tempest_admin_maps = await _visible_maps(principal)
        if surface is not None and surface not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")
        return principal

    async def reload_expired(
        self,
        db_session: AsyncSession,
        *instances: Any,
    ) -> None:
        """Reload rows a failed write expired, before rendering reads them.

        A rollback expires every object in the identity map, not only the
        row that failed: SQLAlchemy's
        ``SessionTransaction._restore_snapshot`` expires all states
        unconditionally, so ``expire_on_commit=False`` does not cover it.
        The error pages still render the signed-in principal (and, for the
        inline formset, the parent row), and reading an expired column
        from async code emits sync IO, which surfaces as
        ``MissingGreenlet``. Awaiting the reload here keeps that IO inside
        the greenlet SQLAlchemy needs.

        Args:
            db_session (AsyncSession): The live DB session.
            *instances (Any): Rows the caller is about to render. Values
                that are not persistent ORM instances are skipped.
        """
        for instance in instances:
            if instance is None:
                continue
            try:
                state = sa_inspect(instance)
            except NoInspectionAvailable:
                continue
            if state.persistent and state.expired:
                await db_session.refresh(instance)

    def render(
        self,
        request: Request,
        template: str,
        context: dict[str, Any],
        *,
        status_code: int = 200,
    ) -> HTMLResponse:
        """Render ``template`` with the SDK's shared context.

        Args:
            request (Request): The inbound request (required by Jinja).
            template (str): The template filename.
            context (dict[str, Any]): Extra template variables.
            status_code (int): HTTP status code.

        Returns:
            HTMLResponse: The rendered response.

        Notes:
            The sidebar navigation is injected here rather than per view
            because every authenticated page shares it. The entries are
            the models the principal may VIEW, computed once by
            ``_resolve_principal`` and read from ``request.state``, so no
            page can fall back to listing the whole registry; a page
            rendered without a resolved principal (login) gets no
            entries.
        """
        prefix = self.prefix
        site = self.site
        stylesheet_version = self.stylesheet_version
        templates = self.templates
        context.setdefault("site", site)
        context.setdefault("messages", [])
        context.setdefault("static_url", f"{prefix}/static")
        context.setdefault("stylesheet_version", stylesheet_version)
        context.setdefault("htmx_url", f"{prefix}{_SCRIPTS_SUBPATH}/htmx.js")
        context.setdefault(
            "nav_models",
            getattr(request.state, "tempest_admin_nav", []),
        )
        context.setdefault(
            "nav_location_maps",
            getattr(request.state, "tempest_admin_maps", []),
        )
        context.setdefault("nav_index_url", f"{prefix}/")
        context.setdefault(
            "nav_search_url",
            f"{prefix}/search"
            if getattr(request.state, "tempest_admin_search", False)
            else None,
        )
        allowed: frozenset[AdminSurfaceEnum] = getattr(
            request.state, "tempest_admin_surfaces", frozenset()
        )
        context.setdefault(
            "nav_logs_url",
            f"{prefix}/logs" if AdminSurfaceEnum.LOGS in allowed else None,
        )
        context.setdefault(
            "nav_sql_url",
            f"{prefix}/sql" if AdminSurfaceEnum.SQL in allowed else None,
        )
        context.setdefault(
            "nav_tasks_url",
            f"{prefix}/tasks" if AdminSurfaceEnum.TASKS in allowed else None,
        )
        context.setdefault(
            "nav_metrics_areas",
            [
                {"title": area.title, "url": f"{prefix}/metrics/{area.slug}"}
                for area in site.metrics_areas
            ]
            if AdminSurfaceEnum.METRICS in allowed
            else [],
        )
        context.setdefault(
            "nav_storage_url",
            f"{prefix}/storage" if AdminSurfaceEnum.STORAGE in allowed else None,
        )
        context.setdefault(
            "nav_blocks_url",
            f"{prefix}/blocks" if AdminSurfaceEnum.BLOCKS in allowed else None,
        )
        return templates.TemplateResponse(
            request,
            template,
            context,
            status_code=status_code,
        )

    def secrets_response(
        self,
        request: Request,
        admin: AdminModel[Any],
        session: AdminSession,
        principal: PrincipalT,
        result: AdminActionResult,
        *,
        reload_safe: bool = False,
    ) -> HTMLResponse:
        """Render a custom action's secrets on the action's own response.

        The values never travel in a redirect: a flash rides the query
        string, which lands in the browser history, the access log and
        the next ``Referer``. The page is marked ``no-store`` so neither
        the browser nor a proxy keeps a copy, and ``no-referrer`` so the
        link back to the list does not leak the action URL either.

        Args:
            request (Request): The inbound request.
            admin (AdminModel[Any]): The model the action ran on.
            session (AdminSession): The validated session.
            principal (PrincipalT): The admin who ran the action; renders the
                panel chrome (header and sidebar) like every other page.
            result (AdminActionResult): The action's result.
            reload_safe (bool): Whether the ``POST`` carried a single-use
                nonce, so a reload cannot run it again; the page's warning
                says which.

        Returns:
            HTMLResponse: The page, status ``200``.
        """
        _render = self.render
        auth_backend = self.auth_backend
        prefix = self.prefix
        response = _render(
            request,
            "action_secrets.html",
            {
                "admin": admin,
                "session": session,
                "user": principal,
                "user_display": auth_backend.display_name(principal),
                "result": result,
                "reload_safe": reload_safe,
                "back_url": f"{prefix}/m/{admin.get_slug()}/",
            },
        )
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def already_processed(self, slug: str) -> RedirectResponse:
        """Answer a resubmitted single-use form without running it again.

        A ``303`` to the list turns the browser's reload of the ``POST``
        into a ``GET``, with a warning flash saying why nothing happened.

        Args:
            slug (str): The admin slug.

        Returns:
            RedirectResponse: Redirect to the list with the flash.
        """
        _t = self.t
        prefix = self.prefix
        query = urlencode(
            {
                "flash": _t("flash.already_submitted"),
                "flash_cat": "warning",
            }
        )
        return RedirectResponse(
            url=f"{prefix}/m/{slug}/?{query}",
            status_code=status.HTTP_303_SEE_OTHER,
        )

    def require_admin(
        self,
        slug: str,
        allowed: Callable[[AdminModel[Any]], bool],
    ) -> AdminModel[Any]:
        """Return the admin for ``slug`` or raise ``404``.

        Args:
            slug (str): The admin slug.
            allowed (Callable[[AdminModel[Any]], bool]): Predicate the
                admin must satisfy (e.g. ``lambda a: a.can_create``);
                a failing predicate is treated as "not found" so
                disabled views don't leak their existence.

        Returns:
            AdminModel[Any]: The matched admin.

        Raises:
            HTTPException: ``404`` when missing or not permitted.
        """
        site = self.site
        admin = site.get(slug)
        if admin is None or not allowed(admin):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        return admin

    async def allows(
        self,
        principal: PrincipalT,
        admin: AdminModel[Any],
        action: AdminPermissionEnum,
    ) -> bool:
        """Return whether ``principal`` may perform ``action`` on ``admin``.

        With no ``access_policy`` configured, everything is allowed (the
        historical behavior) except
        :attr:`AdminPermissionEnum.IMPERSONATE`, which only a policy can
        grant. Otherwise the policy decides.

        Args:
            principal (PrincipalT): The current admin principal.
            admin (AdminModel[Any]): The target admin.
            action (AdminPermissionEnum): The action being attempted.

        Returns:
            bool: ``True`` when permitted.
        """
        access_policy = self.access_policy
        if access_policy is None:
            return action is not AdminPermissionEnum.IMPERSONATE
        result = access_policy(principal, admin, action)
        if isinstance(result, bool):
            return result
        return bool(await result)

    async def require_access(
        self,
        principal: PrincipalT,
        admin: AdminModel[Any],
        action: AdminPermissionEnum,
    ) -> None:
        """Raise ``403`` unless ``principal`` may perform ``action``.

        Args:
            principal (PrincipalT): The current admin principal.
            admin (AdminModel[Any]): The target admin.
            action (AdminPermissionEnum): The action being attempted.

        Raises:
            HTTPException: ``403`` when the policy denies the action.
        """
        _allows = self.allows
        if not await _allows(principal, admin, action):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "forbidden")

    async def allows_custom_action(
        self,
        principal: PrincipalT,
        admin: AdminModel[Any],
        action: AdminAction,
    ) -> bool:
        """Return whether ``principal`` may see and run a custom action.

        Without ``action_policy`` a custom action needs ``EDIT`` on the
        model, as it always did. With one, it needs ``VIEW`` and the
        policy's approval of that action.

        Args:
            principal (PrincipalT): The current admin principal.
            admin (AdminModel[Any]): The model the action belongs to.
            action (AdminAction): The custom action.

        Returns:
            bool: ``True`` when permitted.
        """
        _allows = self.allows
        action_policy = self.action_policy
        if action_policy is None:
            return await _allows(principal, admin, AdminPermissionEnum.EDIT)
        if not await _allows(principal, admin, AdminPermissionEnum.VIEW):
            return False
        result = action_policy(principal, admin, action)
        if isinstance(result, bool):
            return result
        return bool(await result)

    async def permitted_bulk_actions(
        self, principal: PrincipalT, admin: AdminModel[Any]
    ) -> list[tuple[str, str, str]]:
        """Return the bulk actions the principal may run on ``admin``.

        Activate / deactivate need ``EDIT``, delete needs ``DELETE`` and a
        custom action what :func:`_allows_custom_action` says, so the menu
        never offers an action whose ``POST`` would answer ``403``. An empty
        list hides the bulk form.

        Args:
            principal (PrincipalT): The current admin principal.
            admin (AdminModel[Any]): The admin whose list is rendered.

        Returns:
            list[tuple[str, str, str]]: ``(value, label, confirm)`` per
            permitted action.
        """
        _allows = self.allows
        _allows_custom_action = self.allows_custom_action
        site = self.site
        permitted: list[tuple[str, str, str]] = []
        for entry in _bulk_actions(admin, site.locale):
            value = entry[0]
            if value.startswith("custom:"):
                custom = admin.get_action(value.removeprefix("custom:"))
                allowed = custom is not None and await _allows_custom_action(
                    principal, admin, custom
                )
            elif value == "delete":
                allowed = await _allows(principal, admin, AdminPermissionEnum.DELETE)
            else:
                allowed = await _allows(principal, admin, AdminPermissionEnum.EDIT)
            if allowed:
                permitted.append(entry)
        return permitted

    async def visible_nav(self, principal: PrincipalT) -> list[dict[str, str]]:
        """Return the sidebar nav entries the principal may VIEW.

        Args:
            principal (PrincipalT): The current admin principal.

        Returns:
            list[dict[str, str]]: ``{label, url, searchable}`` for each
            allowed model; ``searchable`` is ``"1"`` when the model has
            ``search_fields`` (the global search box shows only then).
        """
        _allows = self.allows
        prefix = self.prefix
        site = self.site
        entries: list[dict[str, str]] = []
        for admin in site.iter_models():
            if await _allows(principal, admin, AdminPermissionEnum.VIEW):
                entries.append(
                    {
                        "label": admin.get_verbose_name_plural(),
                        "url": f"{prefix}/m/{admin.get_slug()}/",
                        "searchable": "1" if admin.search_fields else "",
                    }
                )
        return entries

    def map_admin(self, entry: BRLocationMap) -> AdminModel[Any]:
        """Return the admin a map page asks ``VIEW`` of.

        Args:
            entry (BRLocationMap): The map.

        Returns:
            AdminModel[Any]: The model's registered admin, or a throwaway
            ``AdminModel(model)`` when it is not registered, so a policy
            that decides by ``admin.model`` answers the same.
        """
        site = self.site
        registered = site.get(cast("type[BaseModel]", entry.model))
        if registered is not None:
            return registered
        return AdminModel(cast("type[BaseModel]", entry.model))

    async def visible_maps(self, principal: PrincipalT) -> list[dict[str, str]]:
        """Return the sidebar entries of the map pages the principal may see.

        Args:
            principal (PrincipalT): The current admin principal.

        Returns:
            list[dict[str, str]]: ``{title, url}`` for each map whose model
            the principal may ``VIEW``.
        """
        _allows = self.allows
        _map_admin = self.map_admin
        prefix = self.prefix
        site = self.site
        entries: list[dict[str, str]] = []
        for entry in site.location_maps:
            if await _allows(principal, _map_admin(entry), AdminPermissionEnum.VIEW):
                entries.append(
                    {"title": entry.title, "url": f"{prefix}/maps/{entry.slug}"}
                )
        return entries

    def check_csrf(self, session: AdminSession, token: str) -> None:
        """Reject the request when the submitted CSRF token mismatches.

        Args:
            session (AdminSession): The validated session.
            token (str): The token submitted with the form.

        Raises:
            HTTPException: ``403`` on mismatch.
        """
        if not constant_time_equal(session.csrf_token, token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "csrf token mismatch")
