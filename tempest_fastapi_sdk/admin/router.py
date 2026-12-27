"""HTML router wiring the admin site to FastAPI.

:func:`make_admin_router` builds the shared state into an
:class:`~tempest_fastapi_sdk.admin._router_detail.AdminRouterContext` and
registers each group of routes from its own module (``_routes_*``), in the
order FastAPI matches them. The helpers it used to hold live in the
``_router_*`` modules and are imported back here, so every name this module
exported before #1064 still resolves from it.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import (
    APIRouter,
    HTTPException,
    status,
)
from fastapi.responses import FileResponse

from tempest_fastapi_sdk.admin._frame_guard import (
    ADMIN_DEFAULT_FRAME_ANCESTORS,
    make_frame_guard_route,
)
from tempest_fastapi_sdk.admin._router_base import _SCRIPTS_SUBPATH as _SCRIPTS_SUBPATH
from tempest_fastapi_sdk.admin._router_base import _STATIC_DIR as _STATIC_DIR
from tempest_fastapi_sdk.admin._router_base import _TEMPLATES_DIR as _TEMPLATES_DIR
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_LOGIN_IP_THROTTLE_MAX_ATTEMPTS as ADMIN_LOGIN_IP_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_LOGIN_THROTTLE_MAX_ATTEMPTS as ADMIN_LOGIN_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS as ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_MFA_THROTTLE_MAX_ATTEMPTS as ADMIN_MFA_THROTTLE_MAX_ATTEMPTS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_MFA_THROTTLE_WINDOW_SECONDS as ADMIN_MFA_THROTTLE_WINDOW_SECONDS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_SEARCH_MAX_QUERY_LENGTH as ADMIN_SEARCH_MAX_QUERY_LENGTH,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_SEARCH_MAX_TERMS as ADMIN_SEARCH_MAX_TERMS,
)
from tempest_fastapi_sdk.admin._router_base import (
    ADMIN_SEARCH_RESULTS_PER_MODEL as ADMIN_SEARCH_RESULTS_PER_MODEL,
)
from tempest_fastapi_sdk.admin._router_base import FK_OPTION_CAP as FK_OPTION_CAP
from tempest_fastapi_sdk.admin._router_base import (
    LOOPBACK_HOSTNAMES as LOOPBACK_HOSTNAMES,
)
from tempest_fastapi_sdk.admin._router_base import (
    STYLESHEET_VERSION_LENGTH as STYLESHEET_VERSION_LENGTH,
)
from tempest_fastapi_sdk.admin._router_base import _Pagination as _Pagination
from tempest_fastapi_sdk.admin._router_base import _pluralize as _pluralize
from tempest_fastapi_sdk.admin._router_base import (
    _stylesheet_version as _stylesheet_version,
)
from tempest_fastapi_sdk.admin._router_base import logger as logger
from tempest_fastapi_sdk.admin._router_detail import AdminRouterContext
from tempest_fastapi_sdk.admin._router_queries import (
    _NON_FILTER_PARAMS as _NON_FILTER_PARAMS,
)
from tempest_fastapi_sdk.admin._router_queries import _VERSION_FIELD as _VERSION_FIELD
from tempest_fastapi_sdk.admin._router_queries import _all_of as _all_of
from tempest_fastapi_sdk.admin._router_queries import (
    _coerce_date_bound as _coerce_date_bound,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _coerce_filter_value as _coerce_filter_value,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _CommittedOutOfScopeError as _CommittedOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _count_for_strategy as _count_for_strategy,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _date_shortcut_ranges as _date_shortcut_ranges,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _date_shortcut_url as _date_shortcut_url,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _EditConflictError as _EditConflictError,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _enum_filter_options as _enum_filter_options,
)
from tempest_fastapi_sdk.admin._router_queries import _estimated_rows as _estimated_rows
from tempest_fastapi_sdk.admin._router_queries import _filter_kind as _filter_kind
from tempest_fastapi_sdk.admin._router_queries import (
    _filter_python_type as _filter_python_type,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _fk_filter_value as _fk_filter_value,
)
from tempest_fastapi_sdk.admin._router_queries import _identity_value as _identity_value
from tempest_fastapi_sdk.admin._router_queries import (
    _is_datetime_type as _is_datetime_type,
)
from tempest_fastapi_sdk.admin._router_queries import _localized as _localized
from tempest_fastapi_sdk.admin._router_queries import _page_rows as _page_rows
from tempest_fastapi_sdk.admin._router_queries import _parse_version as _parse_version
from tempest_fastapi_sdk.admin._router_queries import (
    _plain_repository as _plain_repository,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _reaches_every_row as _reaches_every_row,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _resolve_filters_and_order as _resolve_filters_and_order,
)
from tempest_fastapi_sdk.admin._router_queries import (
    _RowOutOfScopeError as _RowOutOfScopeError,
)
from tempest_fastapi_sdk.admin._router_queries import _RowView as _RowView
from tempest_fastapi_sdk.admin._router_queries import _search_rows as _search_rows
from tempest_fastapi_sdk.admin._router_queries import _search_where as _search_where
from tempest_fastapi_sdk.admin._router_queries import _sort_state as _sort_state
from tempest_fastapi_sdk.admin._router_queries import (
    _sortable_columns as _sortable_columns,
)
from tempest_fastapi_sdk.admin._router_queries import _system_metrics as _system_metrics
from tempest_fastapi_sdk.admin._router_queries import _version_token as _version_token
from tempest_fastapi_sdk.admin._router_records import (
    _ACTION_INPUT_FIELD as _ACTION_INPUT_FIELD,
)
from tempest_fastapi_sdk.admin._router_records import (
    _ACTIVITY_SCAN_FACTOR as _ACTIVITY_SCAN_FACTOR,
)
from tempest_fastapi_sdk.admin._router_records import _AUDIT_FIELDS as _AUDIT_FIELDS
from tempest_fastapi_sdk.admin._router_records import (
    _AUDIT_HISTORY_LIMIT as _AUDIT_HISTORY_LIMIT,
)
from tempest_fastapi_sdk.admin._router_records import (
    _AUTOCOMPLETE_LIMIT as _AUTOCOMPLETE_LIMIT,
)
from tempest_fastapi_sdk.admin._router_records import (
    _BULK_EDIT_ACTION as _BULK_EDIT_ACTION,
)
from tempest_fastapi_sdk.admin._router_records import _BULK_FIELD as _BULK_FIELD
from tempest_fastapi_sdk.admin._router_records import (
    _BULK_INPUT_FIELD as _BULK_INPUT_FIELD,
)
from tempest_fastapi_sdk.admin._router_records import (
    _CSV_EMBEDDED_FORMULA_RE as _CSV_EMBEDDED_FORMULA_RE,
)
from tempest_fastapi_sdk.admin._router_records import (
    _CSV_FORMULA_TRIGGERS as _CSV_FORMULA_TRIGGERS,
)
from tempest_fastapi_sdk.admin._router_records import (
    _FORMULA_CELLS_SHOWN as _FORMULA_CELLS_SHOWN,
)
from tempest_fastapi_sdk.admin._router_records import (
    _INLINE_ROW_LIMIT as _INLINE_ROW_LIMIT,
)
from tempest_fastapi_sdk.admin._router_records import (
    _UPLOAD_CHUNK_BYTES as _UPLOAD_CHUNK_BYTES,
)
from tempest_fastapi_sdk.admin._router_records import (
    _audit_event_name as _audit_event_name,
)
from tempest_fastapi_sdk.admin._router_records import (
    _audit_value_for_form as _audit_value_for_form,
)
from tempest_fastapi_sdk.admin._router_records import (
    _build_editable_inline as _build_editable_inline,
)
from tempest_fastapi_sdk.admin._router_records import _bulk_actions as _bulk_actions
from tempest_fastapi_sdk.admin._router_records import (
    _bulk_confirm_text as _bulk_confirm_text,
)
from tempest_fastapi_sdk.admin._router_records import _csv_cell as _csv_cell
from tempest_fastapi_sdk.admin._router_records import (
    _discard_uploads as _discard_uploads,
)
from tempest_fastapi_sdk.admin._router_records import _export_value as _export_value
from tempest_fastapi_sdk.admin._router_records import (
    _format_audit_changes as _format_audit_changes,
)
from tempest_fastapi_sdk.admin._router_records import (
    _impersonation_audit_entry as _impersonation_audit_entry,
)
from tempest_fastapi_sdk.admin._router_records import (
    _prefix_row_fields as _prefix_row_fields,
)
from tempest_fastapi_sdk.admin._router_records import (
    _restorable_values as _restorable_values,
)
from tempest_fastapi_sdk.admin._router_records import _RestoredRow as _RestoredRow
from tempest_fastapi_sdk.admin._router_records import _save_uploads as _save_uploads
from tempest_fastapi_sdk.admin._router_records import _stamp_audit as _stamp_audit
from tempest_fastapi_sdk.admin._router_records import _to_csv as _to_csv
from tempest_fastapi_sdk.admin._router_records import _to_json as _to_json
from tempest_fastapi_sdk.admin._router_records import _upload_refusal as _upload_refusal
from tempest_fastapi_sdk.admin._router_records import _uploaded_keys as _uploaded_keys
from tempest_fastapi_sdk.admin._router_records import _xlsx_cell as _xlsx_cell
from tempest_fastapi_sdk.admin._routes_auth import install_auth_routes
from tempest_fastapi_sdk.admin._routes_blocks import install_block_routes
from tempest_fastapi_sdk.admin._routes_bulk import install_bulk_routes
from tempest_fastapi_sdk.admin._routes_create import install_create_routes
from tempest_fastapi_sdk.admin._routes_detail import install_detail_routes
from tempest_fastapi_sdk.admin._routes_edit import (
    install_edit_routes,
    install_restore_routes,
)
from tempest_fastapi_sdk.admin._routes_impersonation import install_impersonation_routes
from tempest_fastapi_sdk.admin._routes_list import install_list_routes
from tempest_fastapi_sdk.admin._routes_pages import install_page_routes
from tempest_fastapi_sdk.admin._routes_storage import install_storage_routes
from tempest_fastapi_sdk.admin._routes_tools import install_tool_routes
from tempest_fastapi_sdk.admin.auth import AdminAuthBackend
from tempest_fastapi_sdk.admin.display import (
    cell_view,
    format_number,
    humanize_field,
    short_identity,
)
from tempest_fastapi_sdk.admin.i18n import admin_plural, admin_text
from tempest_fastapi_sdk.admin.permissions import (
    AdminAccessPolicy,
    AdminActionPolicy,
    AdminSurfaceEnum,
    AdminSurfacePolicy,
)
from tempest_fastapi_sdk.admin.session import (
    ADMIN_SESSION_MAX_AGE_SECONDS,
    AdminLoginCSRF,
    AdminSessionRevocations,
    AdminSubmissionNonces,
    SessionStore,
    SignedCookieSessionStore,
)
from tempest_fastapi_sdk.admin.site import AdminSite
from tempest_fastapi_sdk.admin.sql_shell import (
    SqlShellService,
)
from tempest_fastapi_sdk.admin.storage import (
    StorageBrowserService,
)
from tempest_fastapi_sdk.admin.tasks import TaskPanelService
from tempest_fastapi_sdk.ssr.assets import make_htmx_router
from tempest_fastapi_sdk.utils.blocks import BlockKeyKindEnum, BlockRegistry
from tempest_fastapi_sdk.utils.throttle import (
    AttemptThrottle,
    InMemoryThrottleBackend,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.audit import BaseAuditLogModel
    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager


def make_admin_router(
    site: AdminSite,
    *,
    db: AsyncDatabaseManager,
    auth_backend: AdminAuthBackend[Any],
    secret_key: str,
    prefix: str = "/admin",
    session_store: SessionStore | None = None,
    cookie_secure: bool = True,
    export_max_rows: int = 5000,
    show_metrics: bool = True,
    show_logs: bool = False,
    log_dir: str | Path = "logs",
    access_policy: AdminAccessPolicy | None = None,
    action_policy: AdminActionPolicy | None = None,
    surface_policy: AdminSurfacePolicy | None = None,
    sql_shell: SqlShellService | None = None,
    tasks: TaskPanelService[Any] | None = None,
    storage: StorageBrowserService | None = None,
    blocks: BlockRegistry | None = None,
    blocks_audit_model: type[BaseAuditLogModel] | None = None,
    mfa_throttle: AttemptThrottle | None = None,
    login_throttle: AttemptThrottle | Literal[False] | None = None,
    login_ip_throttle: AttemptThrottle | Literal[False] | None = None,
    trusted_ip_header: str | None = None,
    session_revocations: AdminSessionRevocations | None = None,
    search_results_per_model: int = ADMIN_SEARCH_RESULTS_PER_MODEL,
    frame_ancestors: str | None = ADMIN_DEFAULT_FRAME_ANCESTORS,
) -> APIRouter:
    """Build the FastAPI router that mounts the admin site.

    Routes attached:

    * ``GET  {prefix}/login`` — login form.
    * ``POST {prefix}/login`` — login submit.
    * ``POST {prefix}/logout`` — clear session + redirect.
    * ``GET/POST {prefix}/mfa`` — TOTP challenge for MFA-enabled
      principals (between the password step and full access).
    * ``GET  {prefix}/`` — dashboard listing registered admins.
    * ``GET  {prefix}/logs`` — structured application logs (when
      ``show_logs=True``).
    * ``GET  {prefix}/m/{slug}/`` — list view (paginated, sortable,
      filterable).
    * ``GET  {prefix}/m/{slug}/export.{fmt}`` — CSV/JSON export of the
      current (filtered + sorted) result set.
    * ``POST {prefix}/m/{slug}/bulk`` — bulk delete / activate /
      deactivate, or a custom action, on the selected rows; a custom action
      declared with ``schema=`` answers its input form first.
    * ``GET/POST {prefix}/m/{slug}/new`` — create form + submit
      (when ``can_create``).
    * ``GET  {prefix}/m/{slug}/{identity}`` — detail view.
    * ``GET/POST {prefix}/m/{slug}/{identity}/edit`` — edit form +
      submit (when ``can_edit``).
    * ``POST {prefix}/m/{slug}/{identity}/delete`` — delete row
      (when ``can_delete``).
    * ``GET/POST {prefix}/m/{slug}/{identity}/impersonate`` — confirm and
      enter the app as the row (when ``AdminModel(impersonate=...)``).
    * ``GET  {prefix}/m/{slug}/{identity}/restore/{entry_id}`` — the edit
      form pre-filled with the values an audit entry replaced (when
      ``audit_model`` and ``can_edit``).
    * ``GET  {prefix}/search`` — global search across every model with
      ``search_fields``.
    * Static files under ``{prefix}/static`` named ``admin_static``.
    * ``GET  {prefix}/_ssr/htmx.js`` — the HTMX bundled in the SDK
      (``ssr/_static/htmx.min.js``), served without a session because the
      login page loads it too. No admin page fetches a script from a
      third-party host.

    Args:
        site (AdminSite): The configured registry.
        db (AsyncDatabaseManager): Active DB manager (used for both
            sessions and the readiness check).
        auth_backend (AdminAuthBackend[Any]): Backend resolving login
            credentials to a principal.
        secret_key (str): Secret used to sign the session cookie.
            32 bytes minimum.
        prefix (str): URL prefix; defaults to ``"/admin"``.
        session_store (SessionStore | None): Override the default
            :class:`SignedCookieSessionStore`.
        cookie_secure (bool): Set the ``Secure`` flag on cookies.
            Default ``True``; disable only for local HTTP dev.
        export_max_rows (int): Hard cap on rows returned by the
            CSV/JSON/XLSX export endpoint, to bound memory. An export
            that matched more rows than the cap carries the first
            ``export_max_rows`` of them, answers with the headers
            ``X-Export-Truncated: true`` and ``X-Total-Count: <matched>``
            and logs a warning on this module's logger. Must be >= 1.
        show_metrics (bool): When ``True`` (default), the dashboard
            renders a CPU/RAM/disk panel via ``MetricsUtils`` — silently
            omitted when the ``[metrics]`` extra is not installed. Set
            ``False`` to skip the per-request sample entirely.
        show_logs (bool): When ``True``, a ``GET {prefix}/logs`` page is
            mounted and a "Logs" entry appears in the sidebar. It reads
            the structured JSON files written by ``configure_logging``
            (see ``log_dir``) and renders them filtered + paginated.
            Defaults to ``False`` (opt-in — log payloads expose
            tracebacks and request metadata).
        log_dir (str | Path): Directory holding the structured log
            files, matching the ``log_dir`` passed to
            ``configure_logging``. Only consulted when ``show_logs`` is
            ``True``. Defaults to ``"logs"``. When the directory has no
            log files yet the page renders an empty state.
        access_policy (AdminAccessPolicy | None): Optional granular RBAC
            hook asked ``(principal, admin, AdminPermissionEnum)`` for every
            model action. ``None`` (default) allows everything (subject
            to the ``AdminModel.can_*`` flags). A policy that denies an
            action yields ``403`` and hides the model from the dashboard
            + nav for ``VIEW``. Composes with the ``can_*`` flags — both
            must allow. It also governs what a page renders of another
            model: inline tables need ``VIEW`` on the child (an editable
            inline's add row ``CREATE``, its delete box ``DELETE``), and
            foreign-key selects, list filters and autocomplete need
            ``VIEW`` on the referenced admin.
        action_policy (AdminActionPolicy | None): Hook asked
            ``(principal, admin, AdminAction)`` before a custom action runs
            and when the list builds its action menu. When set, a custom
            action needs ``VIEW`` on the model (``access_policy``) and this
            policy's approval, and no longer ``EDIT``: one action can be
            granted without the edit form, and one role can run an action
            another cannot. A denied action is left out of the menu and its
            ``POST`` answers ``403``. ``None`` (default) keeps asking
            ``EDIT`` for every custom action.
        surface_policy (AdminSurfacePolicy | None): Hook asked
            ``(principal, AdminSurfaceEnum)`` before the SQL console, the task
            panel (cancel included) or the logs page (export included) is
            served; a denial yields ``403`` and drops the sidebar entry.
            ``None`` (default) allows every surface when ``access_policy``
            is also ``None``, and **denies** every surface once an
            ``access_policy`` is configured: a principal restricted to
            some models would otherwise read any table through the
            console. Pass one to grant the surfaces to the roles that
            should have them.
        sql_shell (SqlShellService | None): When given, mounts the SQL
            console at ``GET/POST {prefix}/sql`` and adds its nav entry.
        tasks (TaskPanelService[Any] | None): When given, mounts the task
            panel at ``GET {prefix}/tasks`` (declared schedule + persisted
            runs), the run detail at ``GET {prefix}/tasks/{job_id}`` and
            the cancel action at ``POST {prefix}/tasks/{job_id}/cancel``,
            and adds its nav entry. Either half of the service may be
            absent; a section with no source is not rendered.
        storage (StorageBrowserService | None): When given, mounts the
            storage browser at ``GET {prefix}/storage`` (folder listing),
            ``GET {prefix}/storage/object`` (one object: metadata, preview,
            text editor), ``GET {prefix}/storage/raw`` (the bytes, ``inline``
            only for inline-safe types) and the ``POST`` writes under
            ``{prefix}/storage/`` (upload, replace, edit, rename, delete),
            and adds its nav entry. A ``read_only`` service answers ``403``
            to every write.
        blocks (BlockRegistry | None): When given, registers this router's
            active login, IP and MFA throttles in it, mounts
            ``GET {prefix}/blocks`` and ``POST {prefix}/blocks/release``,
            and adds the sidebar entry gated by
            :attr:`AdminSurfaceEnum.BLOCKS`.
        blocks_audit_model (type[BaseAuditLogModel] | None): Optional audit
            table receiving one ``EVENT`` row before each block release
            (operator id, source and raw key — never a resolved e-mail),
            and a second one when the release fails.
            Only consulted when ``blocks`` is set.
        mfa_throttle (AttemptThrottle | None): Failure budget for the
            ``POST {prefix}/mfa`` challenge, keyed on the principal, so a
            fresh password login does not reset it. Once spent, the
            challenge answers ``429`` with ``Retry-After`` before the code
            is checked; a correct code resets the key. ``None`` (default)
            allows ``ADMIN_MFA_THROTTLE_MAX_ATTEMPTS`` (5) wrong codes per
            ``ADMIN_MFA_THROTTLE_WINDOW_SECONDS`` (900) on an
            :class:`~tempest_fastapi_sdk.utils.InMemoryThrottleBackend`, which
            counts per process: behind more than one worker, pass an
            :class:`~tempest_fastapi_sdk.utils.AttemptThrottle` on Redis.
        login_throttle (AttemptThrottle | Literal[False] | None): Failure
            budget for ``POST {prefix}/login`` per identifier, keyed
            ``"login:<sha256 of the normalized identifier>"``
            (:func:`~tempest_fastapi_sdk.utils.login_throttle_key`, the key
            ``make_auth_router`` uses). Each attempt reserves one unit
            **before** the password is checked and a successful login
            clears the key, so only failures accumulate; the attempt past
            ``max_attempts`` re-renders the login page with ``429`` and
            ``Retry-After`` whatever the password, so the response is no
            oracle. Spent the same way for an identifier with no account.
            ``None`` (default) allows ``ADMIN_LOGIN_THROTTLE_MAX_ATTEMPTS``
            (5) per ``ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS`` (900) on an
            :class:`~tempest_fastapi_sdk.utils.InMemoryThrottleBackend` — per
            process, so pass one on Redis behind more than one worker.
            ``False`` turns it off.
        login_ip_throttle (AttemptThrottle | Literal[False] | None):
            Failure budget for ``POST {prefix}/login`` per client IP
            (``"admin-login-ip:<addr>"``), for one source trying many
            identifiers. Read before the identifier budget is spent and
            counted only on a refused login; a success does not clear it,
            since one valid account would otherwise reset the counter
            between guesses. ``None`` (default) turns it on with
            ``ADMIN_LOGIN_IP_THROTTLE_MAX_ATTEMPTS`` (20) per 900 s in
            memory **only when** ``trusted_ip_header`` is set, and leaves
            it off otherwise: behind a reverse proxy without that header
            every operator shares the proxy's address, and twenty bad
            logins from anyone would lock all of them out. A throttle
            passed explicitly always applies. ``False`` turns it off.
        trusted_ip_header (str | None): Single edge-set header holding the
            real client IP (e.g. ``"x-real-ip"``) for ``login_ip_throttle``.
            ``None`` uses the transport peer. See
            :func:`~tempest_fastapi_sdk.utils.get_client_ip`.
        session_revocations (AdminSessionRevocations | None): Where
            ``POST {prefix}/logout`` marks the session it ends; every
            request refuses a marked session, so a copy of the cookie
            stops working at logout instead of at ``max_age``. ``None``
            (default) keeps the marks on an
            :class:`~tempest_fastapi_sdk.utils.InMemoryThrottleBackend` for the
            store's ``max_age_seconds`` — per process, so behind more than
            one worker pass ``AdminSessionRevocations(redis_client)``.
            Independently of this, the session is bound to
            :meth:`AdminAuthBackend.credential_fingerprint`, so a password
            change ends every session issued before it, on every replica.
        search_results_per_model (int): Rows the global search lists per
            model. Defaults to :data:`ADMIN_SEARCH_RESULTS_PER_MODEL` (5).
        frame_ancestors (str | None): CSP ``frame-ancestors`` source list
            sent on every admin response, so a foreign page cannot frame
            the panel and turn one decoy click into a write
            (clickjacking). The default ``"'none'"`` also sends
            ``X-Frame-Options: DENY``; ``"'self'"`` lets the same origin
            frame it (``X-Frame-Options: SAMEORIGIN``); any other list
            (``"'self' https://ops.example"``) goes in the CSP only. A
            ``Content-Security-Policy`` a route already set keeps its
            directives and gains ``frame-ancestors``. ``None`` sends
            neither header — leave it to a reverse proxy that already
            does.

    Returns:
        APIRouter: A router ready to attach via ``app.include_router``.

    Raises:
        ImportError: When the ``[admin]`` extra is not installed, so
            Jinja2 is unavailable to render the templates.
        ValueError: When ``search_results_per_model`` or
            ``export_max_rows`` is below 1.
    """
    try:
        from fastapi.templating import Jinja2Templates
    except ImportError as exc:
        raise ImportError(
            "Admin requires the [admin] extra. "
            "Install with `pip install tempest-fastapi-sdk[admin]`."
        ) from exc
    if search_results_per_model < 1:
        raise ValueError("make_admin_router `search_results_per_model` must be >= 1")
    if export_max_rows < 1:
        raise ValueError("make_admin_router `export_max_rows` must be >= 1")

    _mounted_surfaces: tuple[AdminSurfaceEnum, ...] = tuple(
        surface
        for surface, mounted in (
            (AdminSurfaceEnum.LOGS, show_logs),
            (AdminSurfaceEnum.SQL, sql_shell is not None),
            (AdminSurfaceEnum.TASKS, tasks is not None),
            (AdminSurfaceEnum.STORAGE, storage is not None),
            (AdminSurfaceEnum.METRICS, bool(site.metrics_areas)),
            (AdminSurfaceEnum.BLOCKS, blocks is not None),
        )
        if mounted
    )
    store: SessionStore = session_store or SignedCookieSessionStore(
        secret_key,
        secure=cookie_secure,
        path=prefix,
    )
    login_csrf = AdminLoginCSRF(secret_key, secure=cookie_secure, path=prefix)
    revocations: AdminSessionRevocations = session_revocations or (
        AdminSessionRevocations(
            InMemoryThrottleBackend(),
            ttl_seconds=int(
                getattr(store, "max_age_seconds", ADMIN_SESSION_MAX_AGE_SECONDS),
            ),
        )
    )
    nonces = AdminSubmissionNonces(
        revocations.backend, ttl_seconds=revocations.ttl_seconds
    )
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    stylesheet_version = _stylesheet_version()
    templates.env.filters["pluralize"] = _pluralize

    def _field_label(field: str, admin: Any = None) -> str:
        """Resolve a column label through ``admin`` when supplied."""
        if admin is not None and hasattr(admin, "label_for"):
            return str(admin.label_for(field, locale=site.locale))
        return humanize_field(field)

    def _choice_label(admin: Any, field: str, value: object) -> str | None:
        """Look up a display label from ``admin.choices`` when present."""
        if admin is not None and hasattr(admin, "choice_label"):
            result: str | None = admin.choice_label(field, value)
            return result
        return None

    templates.env.filters["cell"] = partial(cell_view, locale=site.locale)
    templates.env.filters["field_label"] = _field_label
    templates.env.globals["choice_label"] = _choice_label
    templates.env.filters["number"] = format_number
    templates.env.filters["short_identity"] = short_identity
    templates.env.globals["t"] = partial(admin_text, site.locale)
    templates.env.globals["tn"] = partial(admin_plural, site.locale)
    templates.env.globals["locale"] = site.locale
    resolved_mfa_throttle: AttemptThrottle = mfa_throttle or AttemptThrottle(
        InMemoryThrottleBackend(),
        max_attempts=ADMIN_MFA_THROTTLE_MAX_ATTEMPTS,
        window_seconds=ADMIN_MFA_THROTTLE_WINDOW_SECONDS,
    )
    resolved_login_throttle: AttemptThrottle | None = (
        None
        if login_throttle is False
        else login_throttle
        or AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=ADMIN_LOGIN_THROTTLE_MAX_ATTEMPTS,
            window_seconds=ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS,
        )
    )
    resolved_login_ip_throttle: AttemptThrottle | None
    if login_ip_throttle is False:
        resolved_login_ip_throttle = None
    elif login_ip_throttle is not None:
        resolved_login_ip_throttle = login_ip_throttle
    elif trusted_ip_header:
        resolved_login_ip_throttle = AttemptThrottle(
            InMemoryThrottleBackend(),
            max_attempts=ADMIN_LOGIN_IP_THROTTLE_MAX_ATTEMPTS,
            window_seconds=ADMIN_LOGIN_THROTTLE_WINDOW_SECONDS,
        )
    else:
        resolved_login_ip_throttle = None
    if blocks is not None:
        if resolved_login_throttle is not None:
            blocks.add_throttle(
                "admin-login",
                resolved_login_throttle,
                kind=BlockKeyKindEnum.IDENTIFIER,
                prefix="login:",
            )
        if resolved_login_ip_throttle is not None:
            blocks.add_throttle(
                "admin-login-ip",
                resolved_login_ip_throttle,
                kind=BlockKeyKindEnum.IP,
                prefix="admin-login-ip:",
            )
        blocks.add_throttle(
            "admin-mfa",
            resolved_mfa_throttle,
            kind=BlockKeyKindEnum.ACCOUNT,
            prefix="admin-mfa:",
        )

    router = APIRouter(
        prefix=prefix,
        include_in_schema=False,
        route_class=make_frame_guard_route(frame_ancestors),
    )
    router.include_router(make_htmx_router(prefix=_SCRIPTS_SUBPATH))

    @router.get("/static/{path:path}", name="admin_static")
    async def static_files(path: str) -> FileResponse:
        """Serve a file from the admin static directory.

        Args:
            path (str): Relative path under the static directory.

        Returns:
            FileResponse: The requested file.

        Raises:
            HTTPException: ``404`` when the file does not exist or
                escapes the static root.
        """
        target = (_STATIC_DIR / path).resolve()
        if _STATIC_DIR not in target.parents and target != _STATIC_DIR:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        if not target.is_file():
            raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
        return FileResponse(target)

    ctx = AdminRouterContext(
        db_session=db.session_dependency,
        mounted_surfaces=_mounted_surfaces,
        access_policy=access_policy,
        action_policy=action_policy,
        auth_backend=auth_backend,
        cookie_secure=cookie_secure,
        export_max_rows=export_max_rows,
        log_dir=log_dir,
        login_csrf=login_csrf,
        nonces=nonces,
        prefix=prefix,
        resolved_login_ip_throttle=resolved_login_ip_throttle,
        resolved_login_throttle=resolved_login_throttle,
        resolved_mfa_throttle=resolved_mfa_throttle,
        revocations=revocations,
        router=router,
        search_results_per_model=search_results_per_model,
        secret_key=secret_key,
        show_logs=show_logs,
        show_metrics=show_metrics,
        site=site,
        sql_shell=sql_shell,
        storage=storage,
        store=store,
        stylesheet_version=stylesheet_version,
        surface_policy=surface_policy,
        tasks=tasks,
        blocks=blocks,
        blocks_audit_model=blocks_audit_model,
        templates=templates,
        trusted_ip_header=trusted_ip_header,
    )
    install_auth_routes(ctx)
    install_page_routes(ctx)
    install_list_routes(ctx)
    install_create_routes(ctx)
    install_bulk_routes(ctx)
    install_detail_routes(ctx)
    install_edit_routes(ctx)
    install_impersonation_routes(ctx)
    install_restore_routes(ctx)
    install_tool_routes(ctx)
    install_storage_routes(ctx)
    install_block_routes(ctx)
    return router


__all__: list[str] = [
    "make_admin_router",
]
