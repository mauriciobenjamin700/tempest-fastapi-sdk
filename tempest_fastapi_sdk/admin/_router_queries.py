"""Row, filter and query helpers of the admin list and detail routes.

Split out of ``admin/router.py`` (#1064).
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import Enum
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import urlencode

from fastapi import (
    Request,
)
from sqlalchemy import and_, select, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.sql.elements import True_

from tempest_fastapi_sdk.admin._router_views import RelatedCountCell
from tempest_fastapi_sdk.admin.config import AdminCountStrategyEnum, AdminModel
from tempest_fastapi_sdk.admin.forms import (
    to_display_timezone,
)
from tempest_fastapi_sdk.db._coercion import coerce_to_column
from tempest_fastapi_sdk.db.search import like_search_condition

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement
    from sqlalchemy.ext.asyncio import AsyncSession


class _RowView:
    """Bound row used by the list template.

    Exposes ``identity`` (the value used in the detail URL) and a
    ``values`` mapping keyed by column name.
    """

    def __init__(
        self,
        instance: Any,
        columns: list[str],
        identity_field: str,
        timezone: tzinfo | None = None,
    ) -> None:
        """Initialize the view.

        Args:
            instance (Any): The ORM row.
            columns (list[str]): Columns to expose.
            identity_field (str): Column to read for the row identity.
            timezone (tzinfo | None): When the admin declares a
                ``display_timezone``, every datetime cell is converted
                to it. The list would otherwise print the stored UTC
                hour beside a form that reads and writes local time,
                which is the same row described two ways.
        """
        self.instance: Any = instance
        self.identity: Any = getattr(instance, identity_field, None)
        self.pk: Any = getattr(instance, "id", None)
        self.related: list[RelatedCountCell] = []
        self.values: dict[str, Any] = {
            col: _localized(getattr(instance, col, None), timezone) for col in columns
        }


def _localized(value: Any, timezone: tzinfo | None) -> Any:
    """Convert a datetime to ``timezone``, leaving anything else alone.

    Args:
        value (Any): The cell value.
        timezone (tzinfo | None): Target zone, or ``None`` to keep UTC.

    Returns:
        Any: The converted datetime, or ``value`` untouched.
    """
    if timezone is None or not isinstance(value, datetime):
        return value
    return to_display_timezone(value, timezone)


class _RowOutOfScopeError(Exception):
    """A write left its row outside the principal's ``row_scope``.

    Raised inside the write's transaction so the rollback discards it;
    the route turns it into the ``error.out_of_scope`` text on the form.
    """


class _CommittedOutOfScopeError(Exception):
    """A ``create_handler`` committed a row outside the scope by itself.

    The row is durable, so the form says so instead of claiming nothing was
    saved, and the router logs it at ``ERROR``.
    """


class _EditConflictError(Exception):
    """The edited row changed after its form was opened."""


_VERSION_FIELD: Final[str] = "_row_version"


def _version_token(admin: Any, instance: Any) -> str | None:
    """Return the row version an edit form carries.

    Args:
        admin (Any): The admin configuration.
        instance (Any): The row being edited.

    Returns:
        str | None: ``updated_at`` in ISO 8601, or ``None`` when the model
        has no ``updated_at`` column (or the row holds no value), which
        turns the lock off for that form.
    """
    if "updated_at" not in admin.column_names():
        return None
    value = getattr(instance, "updated_at", None)
    return value.isoformat() if isinstance(value, datetime) else None


def _parse_version(admin: Any, token: str | None) -> datetime | None:
    """Parse the version posted back by an edit form.

    Args:
        admin (Any): The admin configuration.
        token (str | None): The posted :data:`_VERSION_FIELD`.

    Returns:
        datetime | None: The version to claim, or ``None`` — no lock — when
        the model has no ``updated_at`` or the token is absent or not a
        datetime.
    """
    if token is None or "updated_at" not in admin.column_names():
        return None
    try:
        return datetime.fromisoformat(token)
    except ValueError:
        return None


def _all_of(*clauses: ColumnElement[bool] | None) -> ColumnElement[bool] | None:
    """AND the given clauses, skipping ``None``.

    Args:
        *clauses (ColumnElement[bool] | None): Conditions to combine.

    Returns:
        ColumnElement[bool] | None: ``None`` when every clause is ``None``,
        the single clause when only one is set, their ``AND`` otherwise.
    """
    present = [clause for clause in clauses if clause is not None]
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    return and_(*present)


def _reaches_every_row(scope: ColumnElement[bool] | None) -> bool:
    """Whether a resolved ``row_scope`` leaves the table unrestricted.

    Args:
        scope (ColumnElement[bool] | None): What
            :meth:`AdminModel.scope_for` returned.

    Returns:
        bool: ``True`` for no scope and for ``sqlalchemy.true()``.
    """
    return scope is None or isinstance(scope, True_)


def _plain_repository(admin: Any) -> bool:
    """Whether the list may read rows without the admin's repository.

    The ``estimate`` / ``none`` strategies and the global search build their
    own ``SELECT`` (and ``estimate`` reads the catalog), which skips anything
    a custom ``repository_class`` adds — a tenant filter in an overridden
    ``paginate`` or ``_apply_where``. With one configured they go through
    the repository's ``paginate`` / ``count`` instead.

    Args:
        admin (Any): The admin configuration.

    Returns:
        bool: ``True`` when the admin uses the plain :class:`BaseRepository`.
    """
    return admin.repository_class is None


async def _page_rows(
    repository: Any,
    *,
    filters: dict[str, Any],
    where: ColumnElement[bool] | None,
    order_key: str | None,
    ascending: bool,
    page: int,
    size: int,
) -> list[Any]:
    """Fetch one page plus one row, without counting the result set.

    The query is the one :meth:`BaseRepository.paginate` builds — the same
    filter pipeline, ``WHERE``, ordering and page-size ceiling — minus its
    ``COUNT``. The extra row tells the caller whether a next page exists.

    Args:
        repository (Any): The admin's repository.
        filters (dict[str, Any]): Repository filters.
        where (ColumnElement[bool] | None): Search and scope clause.
        order_key (str | None): Column to order by; ``None`` orders by
            ``created_at`` descending, as ``paginate`` does.
        ascending (bool): Order direction.
        page (int): 1-indexed page.
        size (int): Rows per page.

    Returns:
        list[Any]: Up to ``size + 1`` rows.
    """
    repository._check_page_size(size)
    model = repository.model
    query = select(model)
    if filters:
        query = repository._apply_filters(query, filters)
    query = repository._apply_where(query, where)
    if order_key is None:
        query = query.order_by(model.created_at.desc())
    else:
        column = repository._resolve_order_column(order_key)
        query = query.order_by(column if ascending else column.desc())
    query = query.offset((page - 1) * size).limit(size + 1)
    result = await repository.session.execute(query)
    return list(result.unique().scalars().all())


async def _search_rows(
    repository: Any,
    admin: Any,
    where: ColumnElement[bool] | None,
    limit: int,
) -> tuple[list[Any], bool]:
    """Fetch one model's global-search hits and whether there are more.

    With the plain repository this is :func:`_page_rows` (``limit + 1``
    rows, no ``COUNT``). With a ``repository_class`` it goes through that
    repository's ``paginate``, so an override that isolates tenants applies;
    the page size is capped at the repository's ``max_page_size`` and "more"
    comes from the page's total.

    Args:
        repository (Any): The admin's repository.
        admin (Any): The admin configuration.
        where (ColumnElement[bool] | None): Search and scope clause.
        limit (int): Rows to show.

    Returns:
        tuple[list[Any], bool]: Up to ``limit`` rows, and whether more match.
    """
    if _plain_repository(admin):
        fetched = await _page_rows(
            repository,
            filters={},
            where=where,
            order_key=admin.order_key,
            ascending=admin.order_ascending,
            page=1,
            size=limit,
        )
        return fetched[:limit], len(fetched) > limit
    ceiling: int | None = repository._max_page_size
    size = limit if ceiling is None else max(1, min(limit, ceiling))
    paged = await repository.paginate(
        page=1,
        page_size=size,
        order_by=admin.order_key,
        ascending=admin.order_ascending,
        where=where,
    )
    rows = list(paged["items"])
    return rows, paged["total"] > len(rows)


async def _estimated_rows(db_session: AsyncSession, model: Any) -> int | None:
    """Read PostgreSQL's row estimate for ``model``'s table.

    ``pg_class.reltuples`` is what the planner keeps from the last
    ``VACUUM`` / ``ANALYZE`` (autovacuum runs both), so reading it costs one
    catalog lookup whatever the table size.

    Args:
        db_session (AsyncSession): The DB session.
        model (Any): The mapped model.

    Returns:
        int | None: The estimate, or ``None`` when the dialect is not
        PostgreSQL, the model is a single-table-inheritance subclass (its
        table's statistic counts the sibling classes too) or the table was
        never analyzed (``reltuples = -1``); the caller then counts exactly.
    """
    dialect = db_session.get_bind().dialect
    if dialect.name != "postgresql":
        return None
    mapper = sa_inspect(model)
    parent = mapper.inherits
    if parent is not None and (
        mapper.single or mapper.local_table is parent.local_table
    ):
        return None
    name = dialect.identifier_preparer.format_table(model.__table__)
    result = await db_session.execute(
        text("SELECT reltuples FROM pg_class WHERE oid = to_regclass(:name)"),
        {"name": name},
    )
    value = result.scalar()
    if value is None or value < 0:
        return None
    return int(value)


async def _count_for_strategy(
    admin: Any,
    db_session: AsyncSession,
    scope: ColumnElement[bool] | None,
) -> tuple[int | None, bool]:
    """Count a model's reachable rows the way its ``count_strategy`` says.

    Used by the dashboard cards, which show the whole table: no filter or
    search narrows it, so only the scope decides whether the estimate
    applies.

    Args:
        admin (Any): The admin configuration.
        db_session (AsyncSession): The DB session.
        scope (ColumnElement[bool] | None): The principal's scope.

    Returns:
        tuple[int | None, bool]: ``(count, estimated)``; ``(None, False)``
        under ``count_strategy="none"``.
    """
    strategy = admin.count_strategy
    if not _plain_repository(admin):
        strategy = AdminCountStrategyEnum.EXACT
    if strategy is AdminCountStrategyEnum.NONE:
        return None, False
    if strategy is AdminCountStrategyEnum.ESTIMATE and _reaches_every_row(scope):
        estimate = await _estimated_rows(db_session, admin.model)
        if estimate is not None:
            return estimate, True
    return await admin.build_repository(db_session).count(where=scope), False


def _search_where(admin: Any, q: str) -> ColumnElement[bool] | None:
    """Build the list search: every word, in any of the ``search_fields``.

    The term used to become ``filters[field] = q`` for each search field —
    exact equality, and ANDed across fields — so a partial email found
    nothing and two search fields had to all equal the whole term (#635).
    It is now
    :func:`~tempest_fastapi_sdk.db.search.like_search_condition`: each
    word is an escaped ``ILIKE %word%`` ORed across the fields, and every
    word must match somewhere. ``%`` and ``_`` in the term are literal.
    The autocomplete endpoint already searched this way.

    Args:
        admin (Any): The admin configuration.
        q (str): The search box.

    Returns:
        ColumnElement[bool] | None: The condition, or ``None`` when the
        term is blank or the admin has no ``search_fields``.
    """
    if not admin.search_fields:
        return None
    return like_search_condition(admin.model, q, admin.search_fields)


def _resolve_filters_and_order(
    admin: Any,
    request: Request,
    q: str,
    sort: str,
    direction: str,
    extra_fk_filters: Collection[str] = (),
) -> tuple[dict[str, Any], dict[str, str], str | None, bool, str, bool]:
    """Build the repository filters + ordering from the request.

    Shared by the list view and the export endpoint so both honor the
    same filter / sort semantics. The free-text search is not a filter:
    :func:`_search_where` builds it as a ``WHERE`` of its own.

    Args:
        admin (Any): The admin configuration.
        request (Request): The inbound request (for filter query params).
        q (str): Free-text search term; unused here, kept so both call
            sites read the same request in one call.
        sort (str): Requested sort column (validated against the
            sortable columns; ignored otherwise).
        direction (str): ``"asc"`` or ``"desc"``.
        extra_fk_filters (Collection[str]): Foreign-key columns outside
            ``list_filter`` whose ``filter_<fk>`` value is honoured too —
            the parent filter a related-count link applies.

    Returns:
        tuple: ``(filters, active_filters, order_key, ascending,
        active_sort, active_ascending)`` — ``active_sort`` is ``""``
        when the request did not select a valid sortable column (the
        admin default ordering applies instead).
    """
    filters: dict[str, Any] = {}
    active_filters: dict[str, str] = {}
    for field in admin.list_filter:
        kind = _filter_kind(admin, field)
        if kind == "date":
            py = _filter_python_type(admin, field)
            raw_from = request.query_params.get(f"filter_{field}_from")
            raw_to = request.query_params.get(f"filter_{field}_to")
            zone = admin.display_tzinfo
            bound = _coerce_date_bound(raw_from, py, end=False, zone=zone)
            if bound is not None:
                filters[f"{field}__gte"] = bound
                active_filters[f"filter_{field}_from"] = raw_from or ""
            bound = _coerce_date_bound(raw_to, py, end=True, zone=zone)
            if bound is not None:
                lookup = "lt" if _is_datetime_type(py) else "lte"
                filters[f"{field}__{lookup}"] = bound
                active_filters[f"filter_{field}_to"] = raw_to or ""
            continue
        value = request.query_params.get(f"filter_{field}")
        if value:
            active_filters[f"filter_{field}"] = value
            filters[field] = (
                _fk_filter_value(admin, field, value)
                if kind == "fk"
                else _coerce_filter_value(value)
            )
    for field in extra_fk_filters:
        value = request.query_params.get(f"filter_{field}")
        if value:
            active_filters[f"filter_{field}"] = value
            filters[field] = _fk_filter_value(admin, field, value)
    sortable = _sortable_columns(admin)
    if sort and sort in sortable:
        ascending = direction != "desc"
        return filters, active_filters, sort, ascending, sort, ascending
    return filters, active_filters, admin.order_key, admin.order_ascending, "", True


def _sortable_columns(admin: Any) -> list[str]:
    """Return the displayed columns that map to a real DB column.

    Only real mapped columns can be ordered by, so this filters the
    ``list_display`` down to what is safe to pass to ``ORDER BY``.

    Args:
        admin (Any): The admin configuration.

    Returns:
        list[str]: Sortable column keys.
    """
    real = set(admin.column_names())
    return [col for col in admin.resolved_list_display() if col in real]


def _sort_state(
    admin: Any,
    active_sort: str,
    active_ascending: bool,
    base_params: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Build the per-column sort link + state for the list header.

    Args:
        admin (Any): The admin configuration.
        active_sort (str): The currently active sort column (``""`` for
            none).
        active_ascending (bool): Direction of the active sort.
        base_params (dict[str, str]): Query params to preserve in each
            sort link (search + filters); paging is intentionally reset.

    Returns:
        dict[str, dict[str, Any]]: Keyed by column → ``{url, active,
        ascending}``. Columns absent from the mapping are not sortable.
    """
    state: dict[str, dict[str, Any]] = {}
    for col in _sortable_columns(admin):
        is_active = col == active_sort
        next_dir = "desc" if (is_active and active_ascending) else "asc"
        params = {**base_params, "sort": col, "dir": next_dir}
        state[col] = {
            "url": "?" + urlencode(params),
            "active": is_active,
            "ascending": active_ascending if is_active else None,
        }
    return state


async def _system_metrics() -> dict[str, Any] | None:
    """Return a compact CPU/RAM/disk snapshot for the dashboard.

    Degrades to ``None`` when the ``[metrics]`` extra is missing or the
    sample fails, so the dashboard never errors on metrics.

    Returns:
        dict[str, Any] | None: ``cpu_percent`` / ``mem_percent`` /
        ``mem_used_gb`` / ``mem_total_gb`` / ``disk_percent``, or
        ``None`` when unavailable.
    """
    try:
        from tempest_fastapi_sdk.utils.metrics import MetricsUtils

        snap = await MetricsUtils.snapshot_async()
    except Exception:
        return None
    disk = snap.disks[0] if snap.disks else None
    return {
        "cpu_percent": round(snap.cpu.percent, 1),
        "mem_percent": round(snap.memory.percent, 1),
        "mem_used_gb": round(snap.memory.used_bytes / 1e9, 2),
        "mem_total_gb": round(snap.memory.total_bytes / 1e9, 2),
        "disk_percent": round(disk.percent, 1) if disk else None,
    }


def _fk_filter_value(admin: AdminModel[Any], field: str, raw: str) -> object:
    """Convert a ``filter_<fk>`` value, or match nothing when it does not fit.

    Args:
        admin (AdminModel[Any]): The admin being listed.
        field (str): The foreign-key column name.
        raw (str): The query-string value.

    Returns:
        object: The value in the column's type, or an empty list (an
        ``IN ()`` that matches no row) when it does not convert, the same
        empty page a well-formed id that names no row gets.
    """
    value = _identity_value(getattr(admin.model, field, None), raw)
    return [] if value is None else value


def _identity_value(column: object, identity: str) -> object | None:
    """Convert an identity that crossed a text boundary to its column's type.

    A URL segment, a posted ``ids`` value, an inline row key and a
    foreign-key filter all arrive as ``str``. They are converted with
    :func:`~tempest_fastapi_sdk.db._coercion.coerce_to_column`, the same
    conversion the repository filters use, so a ``Uuid`` column gets a
    :class:`uuid.UUID`, an ``Integer`` one an ``int`` and a ``String`` one
    the text untouched (a UUID-looking code stays a string). A value that
    does not spell the column's type names no row: the caller answers as
    for a missing one (``404``, an empty list, a skipped id) instead of
    letting the driver or the filter engine refuse it (#1043).

    Args:
        column (object): The mapped attribute the value is compared
            against (``Model.id``, ``Model.<identity_field>``, a foreign
            key column).
        identity (str): The raw value.

    Returns:
        object | None: The value in the column's Python type, or ``None``
        when it does not convert.
    """
    try:
        return coerce_to_column(column, identity)
    except ValueError:
        return None


def _coerce_filter_value(raw: str) -> Any:
    """Best-effort coercion of a query-string value to a Python value.

    Recognizes booleans and integers; everything else is returned as
    the original string so the repository's filter pipeline applies
    its usual conventions (``ILIKE`` for strings, etc.).

    Args:
        raw (str): The raw query parameter value.

    Returns:
        Any: The coerced value.
    """
    lowered = raw.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        return int(raw)
    except ValueError:
        return raw


def _filter_python_type(admin: Any, field: str) -> type | None:
    """Return the Python type of a mapped column, or ``None``.

    Args:
        admin (Any): The admin configuration.
        field (str): The column key.

    Returns:
        type | None: The column's Python type, or ``None`` when the
        column is unknown or has no resolvable type.
    """
    column = sa_inspect(admin.model).columns.get(field)
    if column is None:
        return None
    try:
        py: type = column.type.python_type
    except (NotImplementedError, AttributeError):
        return None
    return py


def _filter_kind(admin: Any, field: str) -> str:
    """Classify a list-filter field to pick its widget + query semantics.

    Args:
        admin (Any): The admin configuration.
        field (str): The list-filter field key.

    Returns:
        str: One of ``"fk"`` / ``"bool"`` / ``"enum"`` / ``"date"`` /
        ``"other"``.
    """
    column = sa_inspect(admin.model).columns.get(field)
    if column is None:
        return "other"
    if column.foreign_keys:
        return "fk"
    py = _filter_python_type(admin, field)
    if py is bool:
        return "bool"
    if isinstance(py, type) and issubclass(py, Enum):
        return "enum"
    if isinstance(py, type) and issubclass(py, (datetime, date)):
        return "date"
    return "other"


def _is_datetime_type(py: type | None) -> bool:
    """Tell whether a column's Python type is ``datetime`` (not ``date``).

    Args:
        py (type | None): The column's Python type.

    Returns:
        bool: ``True`` for ``datetime`` and its subclasses.
    """
    return isinstance(py, type) and issubclass(py, datetime)


def _coerce_date_bound(
    raw: str | None,
    py: type | None,
    *,
    end: bool,
    zone: tzinfo | None = None,
) -> Any:
    """Parse a ``YYYY-MM-DD`` filter bound into a date/datetime.

    For a ``datetime`` column the day is the operator's day: it starts at
    midnight in ``zone`` (the admin's ``display_timezone``, UTC when none
    is set) and the bound is returned in UTC. The upper bound is the
    **next** midnight, meant for an exclusive ``<``: a ``23:59:59`` cut
    left out a row stamped ``23:59:59.5``. A ``date`` column compares
    dates and is returned as is.

    Args:
        raw (str | None): The submitted ``date`` input value.
        py (type | None): The column's Python type (``date`` vs
            ``datetime``).
        end (bool): Whether this is the upper bound of the range.
        zone (tzinfo | None): Zone the day is read in; ``None`` is UTC.

    Returns:
        Any: A ``date`` / ``datetime`` bound, or ``None`` when ``raw`` is
        empty or unparseable (the bound is then skipped).
    """
    if not raw:
        return None
    try:
        parsed = date.fromisoformat(raw)
    except ValueError:
        return None
    if _is_datetime_type(py):
        day = parsed + timedelta(days=1) if end else parsed
        return datetime.combine(day, time(0, 0, 0), tzinfo=zone or UTC).astimezone(UTC)
    return parsed


_NON_FILTER_PARAMS: Final[frozenset[str]] = frozenset({"page", "flash", "flash_cat"})


def _date_shortcut_ranges(today: date) -> list[tuple[date, date]]:
    """Return the inclusive day ranges behind the date-filter shortcuts.

    In order: today; the last 7 days and the last 30 days, both ending
    today; this calendar month; the previous calendar month. The bounds
    are dates the filter then reads in the model's ``display_timezone``
    (:func:`_coerce_date_bound`), which is also where ``today`` comes from,
    so "today" is the operator's day, not UTC's.

    Args:
        today (date): The current day in the model's display zone.

    Returns:
        list[tuple[date, date]]: ``(from, to)`` per shortcut, both inclusive.
    """
    first_of_month = today.replace(day=1)
    next_month = (first_of_month + timedelta(days=32)).replace(day=1)
    last_of_previous = first_of_month - timedelta(days=1)
    return [
        (today, today),
        (today - timedelta(days=6), today),
        (today - timedelta(days=29), today),
        (first_of_month, next_month - timedelta(days=1)),
        (last_of_previous.replace(day=1), last_of_previous),
    ]


def _date_shortcut_url(request: Request, field: str, start: date, end: date) -> str:
    """Build the list link that applies one date-range shortcut.

    Every other query parameter — search, the other filters, the sort, the
    lens — is kept as the operator set it; only this field's two bounds
    are replaced, and paging and a pending flash are dropped.

    Args:
        request (Request): The list request whose query is kept.
        field (str): The date column the shortcut filters.
        start (date): The first day, inclusive.
        end (date): The last day, inclusive.

    Returns:
        str: A relative ``?query`` link.
    """
    replaced = {f"filter_{field}_from", f"filter_{field}_to"}
    kept = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key not in replaced and key not in _NON_FILTER_PARAMS
    ]
    kept.append((f"filter_{field}_from", start.isoformat()))
    kept.append((f"filter_{field}_to", end.isoformat()))
    return "?" + urlencode(kept)


def _enum_filter_options(enum_cls: Any) -> list[tuple[str, str]]:
    """Return ``(value, label)`` options for an enum column.

    Args:
        enum_cls (Any): The enum class (an ``Enum`` subclass).

    Returns:
        list[tuple[str, str]]: One pair per member (value, member name).
    """
    return [(str(member.value), member.name) for member in enum_cls]
