"""Dashboard, indicator, map and log routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlencode

from fastapi import (
    Depends,
    HTTPException,
    Query,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from tempest_fastapi_sdk.admin._router_base import (
    _Pagination,
    logger,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _count_for_strategy,
    _system_metrics,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.dashboard import card_entry
from tempest_fastapi_sdk.admin.metrics_page import build_metrics_page, today_in
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
    AdminSurfaceEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.api.routers.logs import (
    LogSource,
    is_log_dir_unset,
    read_log_entries,
    render_entries_json,
    render_entries_markdown,
    resolve_log_files,
    rotated_log_files,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_page_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the dashboard, indicator, map and log routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _allows = ctx.allows
    _db_session = ctx.db_session
    _map_admin = ctx.map_admin
    _recent_activity = ctx.recent_activity
    _render = ctx.render
    _require_access = ctx.require_access
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    auth_backend = ctx.auth_backend
    log_dir = ctx.log_dir
    prefix = ctx.prefix
    router = ctx.router
    show_logs = ctx.show_logs
    show_metrics = ctx.show_metrics
    site = ctx.site

    @router.get("/", name="admin_index")
    async def dashboard(
        request: Request,
        db_session: AsyncSession = Depends(_db_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the dashboard listing registered admins.

        Args:
            request (Request): The inbound request.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The dashboard template.
        """
        principal = await _resolve_principal(request, db_session, session)
        models_view: list[dict[str, Any]] = []
        for admin in site.iter_models():
            if not await _allows(principal, admin, AdminPermissionEnum.VIEW):
                continue
            estimated = False
            try:
                count, estimated = await _count_for_strategy(
                    admin, db_session, await admin.scope_for(principal)
                )
            except Exception:
                logger.exception(
                    "Admin dashboard could not count %s; showing no count",
                    admin.get_slug(),
                )
                count = None
            models_view.append(
                {
                    "admin": admin,
                    "count": count,
                    "count_estimated": estimated,
                    "url": f"{prefix}/m/{admin.get_slug()}/",
                    "new_url": f"{prefix}/m/{admin.get_slug()}/new"
                    if admin.creates
                    and await _allows(principal, admin, AdminPermissionEnum.CREATE)
                    else None,
                }
            )
        cards = await _build_dashboard_cards(db_session)
        return _render(
            request,
            "dashboard.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "models_view": models_view,
                "cards": cards,
                "activity": await _recent_activity(principal, db_session),
                "activity_enabled": bool(site.recent_activity),
                "metrics": await _system_metrics() if show_metrics else None,
            },
        )

    async def _build_dashboard_cards(
        db_session: AsyncSession,
    ) -> list[dict[str, Any]]:
        """Compute the site's business-metric cards for the dashboard.

        A card whose ``compute`` raises is skipped, so one broken metric
        never blanks the whole dashboard. The failure is logged with its
        traceback through the module logger (``logger.exception``), naming
        the card label, so a broken card is visible in the logs instead of
        silently disappearing from the page.

        Args:
            db_session (AsyncSession): The DB session passed to each card.

        Returns:
            list[dict[str, Any]]: Template-ready card descriptors.
        """
        cards: list[dict[str, Any]] = []
        for card in site.dashboard_cards:
            try:
                data = await card.compute(db_session)
            except Exception:
                logger.exception(
                    "Admin dashboard card %r failed to compute; skipping it",
                    card.label,
                )
                continue
            cards.append(
                card_entry(card.label, card.help_text, data, locale=site.locale)
            )
        return cards

    @router.get("/metrics/{slug}", name="admin_metrics_area")
    async def metrics_area(
        request: Request,
        slug: str,
        start: str | None = None,
        end: str | None = None,
        db_session: AsyncSession = Depends(_db_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render one indicator area: one card per field of its schema.

        The page is the ``METRICS`` surface, so a ``surface_policy`` decides
        who opens it. The period, the service call and the cards come from
        :func:`~tempest_fastapi_sdk.admin.metrics_page.build_metrics_page`:
        a refused period answers ``400`` with the error on the page, and a
        failing service renders an error in place of the cards.

        Args:
            request (Request): The inbound request.
            slug (str): The area's URL segment.
            start (str | None): First day of the period, ``YYYY-MM-DD``.
            end (str | None): Last day of the period, ``YYYY-MM-DD``.
            db_session (AsyncSession): The DB session handed to the provider.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The ``metrics_area.html`` page.

        Raises:
            HTTPException: ``404`` for an unknown slug; ``403`` when the
                surface policy denies ``METRICS``.
        """
        area = next((item for item in site.metrics_areas if item.slug == slug), None)
        if area is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "metrics area not found")
        principal = await _resolve_principal(
            request, db_session, session, surface=AdminSurfaceEnum.METRICS
        )
        page = await build_metrics_page(
            area,
            db_session,
            start=start,
            end=end,
            today=today_in(site.display_tzinfo),
            locale=site.locale,
        )
        context: dict[str, Any] = {
            "user": principal,
            "session": session,
            "user_display": auth_backend.display_name(principal),
            **page.context,
        }
        return _render(
            request, "metrics_area.html", context, status_code=page.status_code
        )

    @router.get("/maps/{slug}", name="admin_location_map")
    async def location_map(
        request: Request,
        slug: str,
        db_session: AsyncSession = Depends(_db_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render one location map: Brazil shaded by row count per state.

        When the count raises, the page still renders, with an error in
        place of the map and the traceback in the module logger, like an
        indicator area.

        Args:
            request (Request): The inbound request.
            slug (str): The map's URL segment.
            db_session (AsyncSession): The DB session the counts run on.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The ``location_map.html`` page.

        Raises:
            HTTPException: ``404`` for an unknown slug; ``403`` when the
                ``access_policy`` denies ``VIEW`` on the map's model.
        """
        entry = next((item for item in site.location_maps if item.slug == slug), None)
        if entry is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "location map not found")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, _map_admin(entry), AdminPermissionEnum.VIEW)
        page: dict[str, Any] = {}
        failed = False
        try:
            distribution = await entry.collect(db_session)
        except Exception:
            logger.exception(
                "Admin location map %r failed to count; rendering the error",
                entry.title,
            )
            failed = True
        else:
            page = entry.page_context(distribution)
        return _render(
            request,
            "location_map.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "location_map": entry,
                "failed": failed,
                **page,
            },
        )

    if show_logs:
        _log_base = Path(log_dir)
        _logs_off = is_log_dir_unset(log_dir)
        _logs_page_size = 50
        _logs_export_max = 500

        async def _collect_log_entries(
            source: LogSource, q: str | None
        ) -> list[dict[str, Any]]:
            """Read, filter and sort the log records for a source, newest first.

            Shared by the logs page and the export so the exported document is
            exactly the selection on screen. Duplicating the filter would let the
            two drift, and an export that quietly disagrees with the page it was
            taken from is worse than no export.

            Args:
                source (LogSource): Which log file(s) to read.
                q (str | None): Case-insensitive message substring filter.

            Returns:
                list[dict[str, Any]]: The matching records, newest first.
            """
            if _logs_off:
                return []
            result = await run_in_threadpool(
                partial(read_log_entries, _log_base, source, q=q)
            )
            if result.truncated:
                logger.warning(
                    "Admin log source %r exceeds the per-file read cap; older "
                    "records were not read for this request.",
                    source,
                )
            return result.entries

        @router.get("/logs/export", name="admin_logs_export")
        async def logs_export(
            request: Request,
            source: LogSource = Query(default="all"),
            q: str | None = Query(default=None),
            format: Literal["md", "json"] = Query(default="md"),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Download the current log selection as markdown or JSON.

            Answers the "a 500 happened, paste me the trace" loop. The records
            already carry the formatted traceback under ``exception`` — the SDK's
            exception handlers log with ``exc_info=True`` — so the export is a
            rendering concern, not a capture one. Markdown puts each traceback in
            a fenced block so it survives a paste into an issue; JSON ships the
            records verbatim for tooling.

            Honors the same ``source`` / ``q`` filters as the page, so the file
            matches what the operator was looking at. At most
            ``_logs_export_max`` of the newest matching records are written, and
            the markdown header states the cap when it bites rather than letting
            a partial export read as a complete one.

            Inherits the admin session guard: tracebacks and request metadata are
            exactly the payload that must not be world-readable. The principal
            is reloaded before anything is read, so an account deleted,
            deactivated or demoted after the login is redirected to the login
            page on this request instead of exporting until the cookie expires.
            Nothing here renders the principal, so the reloaded value is not
            kept.

            Args:
                request (Request): The inbound request.
                source (LogSource): Which log file(s) to read.
                q (str | None): Case-insensitive message substring filter.
                format (Literal["md", "json"]): Output format.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated admin session.

            Returns:
                Response: The rendered document as a file attachment.

            Raises:
                HTTPException: ``303`` redirect to the login page when the
                    principal no longer qualifies.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.LOGS
            )
            entries = await _collect_log_entries(source, q)
            total = len(entries)
            window = entries[:_logs_export_max]
            truncated_from = total if total > len(window) else None

            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            if format == "json":
                body = render_entries_json(window)
                media_type = "application/json"
                suffix = "json"
            else:
                body = render_entries_markdown(
                    window,
                    source=source,
                    query=q,
                    truncated_from=truncated_from,
                )
                media_type = "text/markdown; charset=utf-8"
                suffix = "md"

            filename = f"logs-{source}-{stamp}.{suffix}"
            return Response(
                content=body,
                media_type=media_type,
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                },
            )

        @router.get("/logs", name="admin_logs")
        async def logs_view(
            request: Request,
            source: LogSource = Query(default="all"),
            q: str | None = Query(default=None),
            page: int = Query(default=1, ge=1),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> HTMLResponse:
            """Render a filtered, paginated page of structured logs.

            Args:
                request (Request): The inbound request.
                source (LogSource): Which log file(s) to read.
                q (str | None): Case-insensitive message substring filter.
                page (int): The 1-indexed page number.
                db_session (AsyncSession): The DB session.
                session (AdminSession): The validated session.

            The page carries a refresh link (``refresh_url``): the same
            ``source`` and ``q`` without ``page``, so it reloads the newest
            records under the current filter. Records are read from disk on
            every request, so reloading is all a refresh takes; the admin
            ships no JavaScript, and a link keeps it that way. ``read_at``
            shows when this read happened, so a reload that brings nothing
            new still visibly ran.

            Returns:
                HTMLResponse: The logs template (empty state when no log
                files exist on disk).
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.LOGS
            )

            entries = await _collect_log_entries(source, q)

            total = len(entries)
            offset = (page - 1) * _logs_page_size
            window = entries[offset : offset + _logs_page_size]

            available = (
                not _logs_off
                and _log_base.exists()
                and any(
                    candidate.exists() or bool(rotated_log_files(candidate))
                    for candidate in resolve_log_files(_log_base, "all")
                )
            )

            kept_params = {"source": source, "q": q or ""}
            pagination = _Pagination(
                page=page,
                size=_logs_page_size,
                total=total,
                query_params={k: v for k, v in kept_params.items() if v},
            )
            export_query = urlencode(
                {k: v for k, v in kept_params.items() if v},
            )
            export_base = f"{prefix}/logs/export"
            separator = "&" if export_query else ""
            return _render(
                request,
                "logs.html",
                {
                    "user": principal,
                    "session": session,
                    "user_display": auth_backend.display_name(principal),
                    "entries": window,
                    "log_sources": [
                        "all",
                        "debug",
                        "info",
                        "warning",
                        "error",
                        "critical",
                        "500",
                    ],
                    "current_source": source,
                    "query": q or "",
                    "available": available,
                    "pagination": pagination,
                    "export_md_url": (
                        f"{export_base}?{export_query}{separator}format=md"
                    ),
                    "export_json_url": (
                        f"{export_base}?{export_query}{separator}format=json"
                    ),
                    "export_max": _logs_export_max,
                    "refresh_url": (
                        f"{prefix}/logs?{export_query}"
                        if export_query
                        else f"{prefix}/logs"
                    ),
                    "read_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "context_keys": ("path", "method", "status_code", "request_id"),
                },
            )
