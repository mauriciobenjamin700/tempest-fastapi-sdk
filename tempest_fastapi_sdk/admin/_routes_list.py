"""Model list and export routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from fastapi import (
    Depends,
    HTTPException,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._router_base import (
    _Pagination,
    logger,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _all_of,
    _estimated_rows,
    _page_rows,
    _plain_repository,
    _reaches_every_row,
    _resolve_filters_and_order,
    _RowView,
    _search_where,
    _sort_state,
)
from tempest_fastapi_sdk.admin._router_records import (
    _to_csv,
    _to_json,
    _xlsx_cell,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.config import AdminCountStrategyEnum
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.admin.spreadsheet_io import (
    ADMIN_SPREADSHEET_EXTRA,
    XLSX_MEDIA_TYPE,
    build_xlsx,
    spreadsheet_available,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_list_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the model list and export routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _allows = ctx.allows
    _row_session = ctx.row_session
    _filter_specs = ctx.filter_specs
    _parent_filter_chips = ctx.parent_filter_chips
    _parent_filter_fields = ctx.parent_filter_fields
    _permitted_bulk_actions = ctx.permitted_bulk_actions
    _related_count_columns = ctx.related_count_columns
    _render = ctx.render
    _require_access = ctx.require_access
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _t = ctx.t
    auth_backend = ctx.auth_backend
    export_max_rows = ctx.export_max_rows
    nonces = ctx.nonces
    prefix = ctx.prefix
    router = ctx.router
    site = ctx.site

    @router.get("/m/{slug}/", name="admin_list")
    async def list_view(
        request: Request,
        slug: str,
        page: int = 1,
        q: str = "",
        sort: str = "",
        dir: str = "asc",
        lens: str = "",
        flash: str = "",
        flash_cat: str = "success",
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Render the list view for a registered admin.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug from the URL.
            page (int): 1-indexed page number.
            q (str): Free-text search term.
            sort (str): Column to sort by (validated against the
                sortable columns; the admin default applies otherwise).
            dir (str): Sort direction, ``"asc"`` or ``"desc"``.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The list template.

        Notes:
            A lens is a saved preset. Its filters are ANDed underneath the
            user's — user keys win on a conflict — and its ordering applies
            only while the user has not clicked a column sort.

            ``count_strategy`` decides the header count. ``"estimate"``
            reads ``pg_class.reltuples`` only while nothing narrows the
            list — a search, a filter, a lens or a ``row_scope`` other than
            ``true()`` makes the statistic describe rows the operator is not
            looking at, so those count exactly. ``"none"`` and
            ``"estimate"`` fetch one row past the page to know whether a
            next page exists.

            Two query-parameter sets are carried onto the rendered links so
            navigating never silently drops the user's context: pagination
            links keep search, filters and sort (``active_filters`` already
            holds the full ``filter_*`` keys), and sort links keep the same
            minus the paging and sort keys they are about to replace.
        """
        admin = site.get(slug)
        if admin is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown admin")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)

        repository = admin.build_repository(db_session)

        (
            filters,
            active_filters,
            order_key,
            ascending,
            active_sort,
            active_ascending,
        ) = _resolve_filters_and_order(
            admin, request, q, sort, dir, _parent_filter_fields(admin)
        )

        active_lens = admin.get_lens(lens) if lens else None
        if active_lens is not None:
            filters = {**active_lens.filters, **filters}
            if active_lens.order_by and not sort:
                if active_lens.order_by.startswith("-"):
                    order_key, ascending = active_lens.order_by[1:], False
                else:
                    order_key, ascending = active_lens.order_by, True

        page = max(1, page)
        size = max(1, admin.page_size)
        scope = await admin.scope_for(principal)
        search = _search_where(admin, q)
        where = _all_of(search, scope)
        strategy = admin.count_strategy
        narrowed = (
            bool(filters)
            or search is not None
            or active_lens is not None
            or not _reaches_every_row(scope)
        )
        if strategy is AdminCountStrategyEnum.ESTIMATE and narrowed:
            strategy = AdminCountStrategyEnum.EXACT
        if not _plain_repository(admin):
            strategy = AdminCountStrategyEnum.EXACT
        total: int | None
        estimated = False
        has_next: bool | None = None
        if strategy is AdminCountStrategyEnum.EXACT:
            result = await repository.paginate(
                filters=filters,
                page=page,
                page_size=size,
                order_by=order_key,
                ascending=ascending,
                where=where,
            )
            items = result["items"]
            total = result["total"]
        else:
            fetched = await _page_rows(
                repository,
                filters=filters,
                where=where,
                order_key=order_key,
                ascending=ascending,
                page=page,
                size=size,
            )
            has_next = len(fetched) > size
            items = fetched[:size]
            total = None
            if strategy is AdminCountStrategyEnum.ESTIMATE:
                estimate = await _estimated_rows(db_session, admin.model)
                if estimate is None:
                    total = await repository.count(filters=filters, where=where)
                else:
                    total = max(estimate, (page - 1) * size + len(items))
                    estimated = True

        columns = admin.resolved_list_display()
        rows = [
            _RowView(instance, columns, admin.identity_field, admin.display_tzinfo)
            for instance in items
        ]
        related_columns = await _related_count_columns(
            admin, db_session, principal, items
        )
        for index, row in enumerate(rows):
            row.related = [column["cells"][index] for column in related_columns]

        query_params: dict[str, str] = {}
        if q:
            query_params["q"] = q
        if active_lens is not None:
            query_params["lens"] = lens
        query_params.update(active_filters)
        sort_base = dict(query_params)
        if active_sort:
            query_params["sort"] = active_sort
            query_params["dir"] = "asc" if active_ascending else "desc"

        pagination = _Pagination(
            page=page,
            size=size,
            total=total,
            query_params=query_params,
            estimated=estimated,
            has_next=has_next,
        )

        export_query = urlencode(query_params)

        lens_tabs: list[dict[str, Any]] = []
        if admin.lenses:
            lens_tabs.append(
                {
                    "label": _t("list.lens_all"),
                    "url": f"{prefix}/m/{slug}/",
                    "active": active_lens is None,
                }
            )
            for defined in admin.lenses:
                lens_tabs.append(
                    {
                        "label": defined.get_label(),
                        "url": f"{prefix}/m/{slug}/?lens={defined.slug()}",
                        "active": active_lens is not None
                        and active_lens.slug() == defined.slug(),
                    }
                )

        return _render(
            request,
            "list.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "admin": admin,
                "flash": flash,
                "flash_cat": flash_cat,
                "columns": columns,
                "rows": rows,
                "lens_tabs": lens_tabs,
                "pagination": pagination,
                "query": {"q": q},
                "sort_state": _sort_state(
                    admin, active_sort, active_ascending, sort_base
                ),
                "export_query": export_query,
                "can_create": admin.creates
                and await _allows(principal, admin, AdminPermissionEnum.CREATE),
                "new_label": admin.create_handler.label
                if admin.create_handler is not None
                and admin.create_handler.label is not None
                else None,
                "new_url": f"{prefix}/m/{slug}/new",
                "bulk_actions": await _permitted_bulk_actions(principal, admin),
                "submission_nonce": nonces.issue(),
                "bulk_url": f"{prefix}/m/{slug}/bulk",
                "filters": await _filter_specs(admin, request, db_session, principal),
                "related_columns": related_columns,
                "parent_filters": await _parent_filter_chips(
                    admin,
                    request,
                    db_session,
                    principal,
                    _parent_filter_fields(admin),
                ),
                "xlsx_available": spreadsheet_available(),
            },
        )

    @router.get("/m/{slug}/export.{fmt}", name="admin_export")
    async def export_view(
        request: Request,
        slug: str,
        fmt: str,
        q: str = "",
        sort: str = "",
        dir: str = "asc",
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> Response:
        """Export the current (filtered + sorted) result set as CSV/JSON/XLSX.

        The ``.xlsx`` holds the cells the CSV holds — datetimes as the same
        ISO 8601 text in UTC — in one sheet, with numbers and booleans kept
        as such; a text cell starting with ``=`` stays text. It needs the
        ``[spreadsheet]`` extra: without it the request is redirected to the
        list with a message naming the extra.

        Args:
            request (Request): The inbound request.
            slug (str): The admin slug.
            fmt (str): ``"csv"``, ``"json"`` or ``"xlsx"``.
            q (str): Free-text search term (same semantics as the list).
            sort (str): Sort column.
            dir (str): Sort direction.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            Response: An attachment with the serialized rows, or a ``303``
            to the list when ``.xlsx`` is asked without the extra.

        Raises:
            HTTPException: ``404`` for an unknown admin or unsupported
                format.
        """
        admin = site.get(slug)
        if admin is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown admin")
        if fmt not in {"csv", "json", "xlsx"}:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "unsupported format")
        principal = await _resolve_principal(request, db_session, session)
        await _require_access(principal, admin, AdminPermissionEnum.VIEW)
        if fmt == "xlsx" and not spreadsheet_available():
            query = urlencode(
                {
                    "flash": _t(
                        "export.error.xlsx_extra", extra=ADMIN_SPREADSHEET_EXTRA
                    ),
                    "flash_cat": "error",
                }
            )
            return RedirectResponse(
                url=f"{prefix}/m/{slug}/?{query}",
                status_code=status.HTTP_303_SEE_OTHER,
            )

        repository = admin.build_repository(db_session)
        filters, _active, order_key, ascending, _sort, _asc = (
            _resolve_filters_and_order(
                admin, request, q, sort, dir, _parent_filter_fields(admin)
            )
        )
        result = await repository.paginate(
            filters=filters,
            page=1,
            page_size=export_max_rows,
            order_by=order_key,
            ascending=ascending,
            where=_all_of(_search_where(admin, q), await admin.scope_for(principal)),
        )
        columns = admin.resolved_list_display()
        items = result["items"]
        filename = f"{admin.get_slug()}.{fmt}"

        payload: str | bytes
        if fmt == "csv":
            payload = _to_csv(columns, items)
            media = "text/csv; charset=utf-8"
        elif fmt == "xlsx":
            payload = build_xlsx(
                admin.get_slug(),
                columns,
                [
                    [_xlsx_cell(getattr(instance, col, None)) for col in columns]
                    for instance in items
                ],
            )
            media = XLSX_MEDIA_TYPE
        else:
            payload = _to_json(columns, items)
            media = "application/json; charset=utf-8"
        headers: dict[str, str] = {
            "content-disposition": f'attachment; filename="{filename}"'
        }
        total = int(result["total"])
        if total > len(items):
            headers["x-export-truncated"] = "true"
            headers["x-total-count"] = str(total)
            logger.warning(
                "admin export of %s truncated: %d of %d rows (export_max_rows=%d)",
                admin.get_slug(),
                len(items),
                total,
                export_max_rows,
            )
        return Response(content=payload, media_type=media, headers=headers)
