"""Global search, SQL console and task panel routes of the admin.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from uuid import UUID

from fastapi import (
    Depends,
    Form,
    Request,
    status,
)
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_SEARCH_MAX_QUERY_LENGTH,
    ADMIN_SEARCH_MAX_TERMS,
)
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _all_of,
    _search_rows,
    _search_where,
)
from tempest_fastapi_sdk.admin.auth import PrincipalT
from tempest_fastapi_sdk.admin.forms import (
    fk_label,
)
from tempest_fastapi_sdk.admin.permissions import (
    AdminPermissionEnum,
    AdminSurfaceEnum,
)
from tempest_fastapi_sdk.admin.session import (
    AdminSession,
)
from tempest_fastapi_sdk.admin.sql_shell import (
    SqlShellDenied,
    SqlShellError,
)
from tempest_fastapi_sdk.tasks.jobs import (
    CANCELLABLE_JOB_STATUSES,
    JobStatusEnum,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


def install_tool_routes(ctx: AdminRouterContext[PrincipalT]) -> None:
    """Register the global search, SQL console and task panel routes of the admin.

    Routes go on ``ctx.router`` in declaration order, the order FastAPI
    matches them in; :func:`make_admin_router` calls the installers in
    the order the routes had inside it before #1064.

    Args:
        ctx (AdminRouterContext[PrincipalT]): The state built by
            :func:`~tempest_fastapi_sdk.admin.router.make_admin_router`.
    """
    _allows = ctx.allows
    _check_csrf = ctx.check_csrf
    _db_session = ctx.db_session
    _render = ctx.render
    _require_session = ctx.require_session
    _resolve_principal = ctx.resolve_principal
    _row_session = ctx.row_session
    _t = ctx.t
    auth_backend = ctx.auth_backend
    prefix = ctx.prefix
    router = ctx.router
    search_results_per_model = ctx.search_results_per_model
    site = ctx.site
    sql_shell = ctx.sql_shell
    tasks = ctx.tasks

    @router.get("/search", name="admin_search")
    async def global_search(
        request: Request,
        q: str = "",
        db_session: AsyncSession = Depends(_row_session),
        session: AdminSession = Depends(_require_session),
    ) -> HTMLResponse:
        """Search every model with ``search_fields`` at once.

        Each model is searched with the list's own condition
        (:func:`_search_where`), ANDed with the principal's ``row_scope``,
        and only when the principal has ``VIEW`` on it; up to
        ``search_results_per_model`` rows per model link to their detail.
        A blank term runs no query, and so does one longer than
        :data:`ADMIN_SEARCH_MAX_QUERY_LENGTH` characters or with more than
        :data:`ADMIN_SEARCH_MAX_TERMS` words (``400``): each word is one
        ``ILIKE`` per search field per model.

        Args:
            request (Request): The inbound request.
            q (str): The search term.
            db_session (AsyncSession): The DB session.
            session (AdminSession): The validated session.

        Returns:
            HTMLResponse: The results page.
        """
        principal = await _resolve_principal(request, db_session, session)
        term = q.strip()
        groups: list[dict[str, Any]] = []
        too_long = (
            len(term) > ADMIN_SEARCH_MAX_QUERY_LENGTH
            or len(term.split()) > ADMIN_SEARCH_MAX_TERMS
        )
        if term and not too_long:
            for admin in site.iter_models():
                if not admin.search_fields:
                    continue
                if not await _allows(principal, admin, AdminPermissionEnum.VIEW):
                    continue
                search = _search_where(admin, term)
                if search is None:
                    continue
                where = _all_of(search, await admin.scope_for(principal))
                rows, more = await _search_rows(
                    admin.build_repository(db_session),
                    admin,
                    where,
                    search_results_per_model,
                )
                if not rows:
                    continue
                slug = admin.get_slug()
                groups.append(
                    {
                        "label": admin.get_verbose_name_plural(),
                        "list_url": f"{prefix}/m/{slug}/?{urlencode({'q': term})}",
                        "more": more,
                        "results": [
                            {
                                "label": fk_label(admin, row),
                                "url": f"{prefix}/m/{slug}/"
                                f"{getattr(row, admin.identity_field)}",
                            }
                            for row in rows
                        ],
                    }
                )
        return _render(
            request,
            "search.html",
            {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "query": term,
                "groups": groups,
                "too_long": too_long,
                "max_length": ADMIN_SEARCH_MAX_QUERY_LENGTH,
                "max_terms": ADMIN_SEARCH_MAX_TERMS,
            },
            status_code=status.HTTP_400_BAD_REQUEST if too_long else status.HTTP_200_OK,
        )

    if sql_shell is not None:
        _shell = sql_shell

        async def _sql_context(
            session: AdminSession,
            principal: Any,
        ) -> dict[str, Any]:
            """Build the template context describing the active policy.

            The policy is shown on the page so the operator knows the
            limits before typing, rather than discovering them through
            refusals. The chrome (header, logout form, sidebar) is built
            from the reloaded principal, the same way the task panel does,
            so the sidebar lists only the models that principal may view.

            Args:
                session (AdminSession): The validated admin session, whose
                    CSRF token the console form submits.
                principal (Any): The principal reloaded for this request.

            Returns:
                dict[str, Any]: The base context.
            """
            policy = _shell.policy
            return {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "capabilities": sorted(str(item) for item in policy.capabilities),
                "allowed_tables": sorted(policy.allowed_tables),
                "denied_tables": sorted(policy.denied_tables),
                "max_rows": policy.max_rows,
                "read_only": policy.read_only,
                "principal_label": session.principal_id,
            }

        @router.get("/sql", response_class=HTMLResponse, name="admin_sql")
        async def sql_console(
            request: Request,
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Render the empty SQL console.

            Args:
                request (Request): The incoming request.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: The console page.

            Raises:
                HTTPException: ``303`` redirect to the login page when the
                    principal no longer qualifies.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.SQL
            )
            return _render(
                request,
                "sql_shell.html",
                await _sql_context(session, principal),
            )

        @router.post("/sql", response_class=HTMLResponse, name="admin_sql_run")
        async def sql_console_run(
            request: Request,
            sql: str = Form(default=""),
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Run a statement and render the result or the refusal.

            A refusal and a database error are rendered differently on
            purpose: "you may not do that" and "your SQL is wrong" send
            the operator to different fixes, and collapsing them into one
            red box wastes the distinction the service went to the trouble
            of making.

            Args:
                request (Request): The incoming request.
                sql (str): The submitted statement.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: The console page with the outcome.

            Raises:
                HTTPException: ``303`` redirect to the login page when the
                    principal no longer qualifies, before the statement
                    reaches the shell; ``403`` on CSRF mismatch.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.SQL
            )
            _check_csrf(session, csrf_token)
            context = await _sql_context(session, principal)
            context["submitted"] = sql
            try:
                context["result"] = await _shell.execute(
                    sql,
                    principal=str(session.principal_id),
                )
            except SqlShellDenied as exc:
                context["error_kind"] = _t("sql.error.denied")
                context["error"] = str(exc)
            except SqlShellError as exc:
                context["error_kind"] = _t("sql.error.failed")
                context["error"] = str(exc)
            return _render(request, "sql_shell.html", context)

    if tasks is not None:
        _panel = tasks

        @router.get("/tasks", response_class=HTMLResponse, name="admin_tasks")
        async def task_panel(
            request: Request,
            status: str = "",
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Render the declared schedule and the persisted runs.

            Neither section is invented: the schedule is the broker's own
            registry and the runs are rows a worker wrote. Live queue
            depth is not shown because TaskIQ exposes none.

            Args:
                request (Request): The incoming request.
                status (str): Optional job status to filter the runs by.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal the chrome renders.
                session (AdminSession): The validated session.

            Returns:
                Response: The task panel page.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.TASKS
            )
            runs = await _panel.recent_runs(status=status or None)
            return _render(
                request,
                "tasks.html",
                {
                    "user": principal,
                    "session": session,
                    "user_display": auth_backend.display_name(principal),
                    "shows_runs": _panel.shows_runs,
                    "shows_schedule": _panel.shows_schedule,
                    "runs": runs,
                    "schedule": _panel.schedule(),
                    "status_filter": status,
                    "statuses": sorted(JobStatusEnum),
                    "tasks_url": f"{prefix}/tasks",
                },
            )

        @router.get(
            "/tasks/{job_id}",
            response_class=HTMLResponse,
            name="admin_task_detail",
        )
        async def task_detail(
            request: Request,
            job_id: UUID,
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Render one run: progress, stage, attempts and error.

            Args:
                request (Request): The incoming request.
                job_id (UUID): The run to show.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal the chrome renders.
                session (AdminSession): The validated session.

            Returns:
                Response: The detail page, or a 404 page when the row is
                gone — a job an operator can reach by URL after a
                retention sweep is exactly the case that would otherwise
                raise.
            """
            principal = await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.TASKS
            )
            chrome: dict[str, Any] = {
                "user": principal,
                "session": session,
                "user_display": auth_backend.display_name(principal),
                "tasks_url": f"{prefix}/tasks",
            }
            job = await _panel.run(job_id)
            if job is None:
                return _render(
                    request,
                    "task_detail.html",
                    {**chrome, "job": None},
                    status_code=404,
                )
            return _render(
                request,
                "task_detail.html",
                {
                    **chrome,
                    "job": job,
                    "cancellable": job.status in CANCELLABLE_JOB_STATUSES,
                    "cancel_url": f"{prefix}/tasks/{job_id}/cancel",
                },
            )

        @router.post("/tasks/{job_id}/cancel", name="admin_task_cancel")
        async def task_cancel(
            request: Request,
            job_id: UUID,
            csrf_token: str = Form(...),
            db_session: AsyncSession = Depends(_db_session),
            session: AdminSession = Depends(_require_session),
        ) -> Response:
            """Ask a queued or running job to stop, then show it again.

            Cancelling is cooperative: the row flips and the worker
            notices at its next progress tick, so the page the operator
            lands on may still say ``running`` for a moment. Saying that
            on the page beats implying the work stopped.

            Args:
                request (Request): The incoming request.
                job_id (UUID): The run to cancel.
                csrf_token (str): CSRF token from the form.
                db_session (AsyncSession): The DB session, used to resolve
                    the principal.
                session (AdminSession): The validated session.

            Returns:
                Response: A redirect back to the run's detail page.

            Raises:
                HTTPException: ``303`` redirect to the login page when the
                    principal no longer qualifies, before the row is
                    touched; ``403`` on CSRF mismatch.
            """
            await _resolve_principal(
                request, db_session, session, surface=AdminSurfaceEnum.TASKS
            )
            _check_csrf(session, csrf_token)
            await _panel.cancel(job_id)
            return RedirectResponse(
                f"{prefix}/tasks/{job_id}",
                status_code=status.HTTP_303_SEE_OTHER,
            )
