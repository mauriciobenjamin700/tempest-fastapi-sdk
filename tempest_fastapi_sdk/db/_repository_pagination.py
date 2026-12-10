"""Offset, cursor and incremental-sync pagination of the repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import (
    Any,
)

from sqlalchemy import (
    Select,
    func,
    select,
)

from tempest_fastapi_sdk.db._repository_reads import _RepositoryReads
from tempest_fastapi_sdk.db._repository_types import (
    DEFAULT_SYNC_WATERMARK_LAG,
    ModelType,
    PrimaryKeyT,
    ResponseT,
    _coerce_cursor_value,
)
from tempest_fastapi_sdk.db.expressions import (
    WhereClause,
)
from tempest_fastapi_sdk.db.pages import ChangesPageDict, CursorPageDict, OffsetPageDict
from tempest_fastapi_sdk.exceptions.validation import (
    ValidationException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow


class _RepositoryPagination(_RepositoryReads[ModelType, ResponseT, PrimaryKeyT]):
    """Page through rows by offset, by keyset cursor, or by change watermark."""

    @staticmethod
    def _count_query(query: Select[Any]) -> Select[tuple[int]]:
        """Build the ``COUNT(*)`` statement that totals ``query``'s rows.

        The ``ORDER BY`` is dropped before ``query`` becomes the counted
        subquery: ordering cannot change how many rows a statement
        returns, and keeping it makes the database sort every matching
        row only to count them (SQLite plans a ``TEMP B-TREE`` for an
        unindexed column). Dropping it also sidesteps PostgreSQL's
        ``SELECT DISTINCT`` rule that every ``ORDER BY`` expression
        appear in the select list. A ``DISTINCT ON`` statement keeps one
        row per group with or without the ordering, so its count is
        unchanged too.

        The ordering stays when ``query`` carries a ``LIMIT``,
        ``OFFSET`` or ``FETCH``: ``FETCH ... WITH TIES`` returns a number
        of rows that depends on the order, and keeping the ordering in
        all three keeps the counted set exactly the one the caller
        built. SQLAlchemy exposes no public accessor for those clauses,
        hence the read of the ``Select`` private attributes.

        Args:
            query (Select[Any]): The filtered statement to count.

        Returns:
            Select[tuple[int]]: ``SELECT count(*) FROM (<query>)``.
        """
        if (
            query._limit_clause is None
            and query._offset_clause is None
            and query._fetch_clause is None
        ):
            query = query.order_by(None)
        return select(func.count()).select_from(query.subquery())

    async def paginate(
        self,
        filters: dict[str, Any] | None = None,
        order_by: str | None = None,
        page: int = 1,
        page_size: int = 20,
        ascending: bool = True,
        query: Select[Any] | None = None,
        where: WhereClause | None = None,
    ) -> OffsetPageDict[ModelType]:
        """Return a single page of records matching ``filters``.

        When ``order_by`` is ``None``, falls back to
        ``self.model.created_at.desc()``. The total count is computed
        from the same filtered (and possibly joined) query, so custom
        queries with joins still report a correct total.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by (str | None): Column name to order by, or
                ``None`` to fall back to ``created_at desc``.
            page (int): The 1-indexed page number.
            page_size (int): The number of items per page.
            ascending (bool): Whether to order ascending. Ignored
                when ``order_by`` is ``None``.
            query (Select[Any] | None): A pre-built ``Select``; if
                ``None``, defaults to ``select(self.model)``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``; applied to both the page and its count.

        Returns:
            OffsetPageDict[ModelType]: A mapping with keys ``items``, ``total``,
            ``page``, ``page_size``, ``pages`` — the same names
            :class:`BasePaginationSchema` declares, so the envelope maps
            across field by field.

        Raises:
            OrderByNotAllowedException: When ``order_by`` names something
                that is not a mapped column, or is outside
                ``orderable_columns``. It arrives from a query parameter,
                so a bad value answers 422 rather than crashing the
                request.
            ValidationException: When ``page`` or ``page_size`` is below 1.
                A negative ``OFFSET`` is a database error on Postgres, so
                the refusal happens before the query is built.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``page_size`` exceeds it.
        """
        if page < 1:
            raise ValidationException(
                message="page must be at least 1",
                field="page",
                details={"page": page},
            )
        self._check_page_size(page_size)
        if query is None:
            query = select(self.model)

        if filters:
            query = self._apply_filters(query, filters)

        query = self._apply_where(query, where)
        count_query = self._count_query(query)

        if order_by is None:
            query = query.order_by(self._created_at_column.desc())
        else:
            column = self._resolve_order_column(order_by)
            query = query.order_by(column if ascending else column.desc())

        total_result = await self.session.execute(count_query)
        total = total_result.scalar() or 0

        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)

        result = await self.session.execute(query)
        items = list(result.unique().scalars().all())

        pages = (total + page_size - 1) // page_size

        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
        }

    async def cursor_paginate(
        self,
        filters: dict[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 20,
        order_by: str = "created_at",
        ascending: bool = False,
        query: Select[Any] | None = None,
    ) -> CursorPageDict[ModelType]:
        """Return a single cursor-paginated page of records.

        Cursor pagination orders by ``(order_by, id)`` so the result
        is stable under concurrent inserts and scales without a
        ``COUNT(*)``. The cursor encodes the last row's
        ``(order_by_value, id)`` so the next page can continue
        precisely past it. The encoded value is JSON, so it comes back
        as a string for every non-JSON type; it is rehydrated into the
        column's Python type (``datetime``, ``date``, ``time``,
        ``UUID``, ``Decimal``, ``Enum``) before the comparison is built,
        which is what keeps the predicate valid on PostgreSQL.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            cursor (str | None): Opaque cursor from the previous page;
                ``None`` requests the first page.
            limit (int): Maximum items to return in this page.
            order_by (str): Column to sort by. Must be a mapped,
                ``NOT NULL`` column: the keyset comparison skips ``NULL``,
                so a nullable column is refused with
                ``OrderByNotAllowedException`` (``details["reason"]`` is
                ``"nullable"``). ``created_at`` and ``id`` qualify.
            ascending (bool): Whether to sort ascending. Defaults to
                ``False``.
            query (Select[Any] | None): A pre-built ``Select`` to
                paginate; if ``None``, defaults to
                ``select(self.model)``. Mirrors :meth:`paginate` so a
                hand-built query (joins, ``IS NULL`` predicates the
                filter dict can't express, etc.) can still be
                cursor-paginated. ``filters`` and the cursor/order
                clauses are applied on top of it.

        Returns:
            CursorPageDict[ModelType]: Mapping with ``items``, ``next_cursor``,
            ``has_more`` and ``limit``.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column on the model, is outside ``orderable_columns``, or
                is nullable — it comes from a query parameter, so a bad
                value is a 422 and not a server error.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``limit`` exceeds it.
            ValidationException: When ``limit`` is below 1, or when
                ``cursor`` is malformed — not
                base64 JSON, missing ``value`` / ``id``, or carrying a
                value that does not convert into the column's type. The
                cursor comes from the client, so this is a 422 with
                ``field="cursor"``, not a server error.
        """
        from tempest_fastapi_sdk.schemas.pagination import (
            decode_cursor,
            encode_cursor,
        )

        self._check_page_size(limit)
        column = self._resolve_cursor_order_column(order_by)

        if query is None:
            query = select(self.model)
        if filters:
            query = self._apply_filters(query, filters)

        if cursor is not None:
            try:
                payload = decode_cursor(cursor)
            except ValueError as exc:
                raise ValidationException(
                    message="Invalid cursor",
                    field="cursor",
                ) from exc
            if payload.get("value") is None or payload.get("id") is None:
                raise ValidationException(message="Invalid cursor", field="cursor")
            last_value = _coerce_cursor_value(column, payload["value"])
            last_id = _coerce_cursor_value(self._id_column, payload["id"])
            if ascending:
                query = query.where(
                    (column > last_value)
                    | ((column == last_value) & (self._id_column > last_id)),
                )
            else:
                query = query.where(
                    (column < last_value)
                    | ((column == last_value) & (self._id_column < last_id)),
                )

        primary = column if ascending else column.desc()
        secondary = self._id_column if ascending else self._id_column.desc()
        query = query.order_by(primary, secondary).limit(limit + 1)

        result = await self.session.execute(query)
        rows = list(result.unique().scalars().all())
        has_more = len(rows) > limit
        items = rows[:limit]

        next_cursor: str | None = None
        if has_more and items:
            last = items[-1]
            next_cursor = encode_cursor(
                {
                    "value": getattr(last, order_by),
                    "id": last.id,
                },
            )

        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "limit": limit,
        }

    async def changes_since(
        self,
        since: datetime | None,
        *,
        filters: dict[str, Any] | None = None,
        cursor: str | None = None,
        limit: int = 50,
        order_by: str = "updated_at",
        include_deleted: bool = True,
        watermark_lag: timedelta = DEFAULT_SYNC_WATERMARK_LAG,
    ) -> ChangesPageDict[ModelType]:
        """Return the rows that changed since a high-water mark.

        The backbone of offline-first / delta sync: an offline client
        (mobile app, PWA) replays only what changed since its last
        successful pull instead of refetching the whole table. Rows are
        ordered ascending by ``order_by`` (oldest change first) and
        tie-broken by ``id``, so the client can advance its watermark
        monotonically and resume mid-stream with the returned cursor.

        Recommended watermark protocol:

        1. First sync: call with ``since=None`` (returns everything,
           cursor-paginated). Drain every page via ``next_cursor``.
        2. Persist the returned ``server_time`` (NOT the max
           ``updated_at`` of the items) as the next ``since``.
        3. Next sync: call with that ``since``. The filter is
           ``updated_at > since`` (strict), and ``server_time`` is
           captured *before* the query runs, so a write stamped after
           that instant surfaces on the following pull.

        ``server_time`` is set ``watermark_lag`` behind the instant the
        query started (:data:`DEFAULT_SYNC_WATERMARK_LAG`, five seconds).
        ``updated_at`` is stamped at flush time, not at commit, so a write
        that flushed before the pull and committed after it is older than
        the pull; with the mark at "now" no incremental pull would ever
        return it. Behind by the lag, the next pull re-reads the window and
        finds it, as long as its transaction lasted less than the lag. The
        same covers replicas whose clocks disagree by less than the lag.
        Rows changed inside the window therefore arrive twice: apply items
        idempotently (upsert by ``id``). ``timedelta(0)`` restores the
        mark at "now", and the loss with it.

        When the model mixes in
        :class:`tempest_fastapi_sdk.db.SoftDeleteMixin`, keep
        ``include_deleted=True`` (the default) so soft-deleted rows are
        returned as tombstones (``deleted_at`` set) and the client can
        mirror the deletion locally. A pull that filtered them out would
        leave deleted rows stranded on the device forever.

        Args:
            since (datetime | None): Only rows whose ``order_by`` column
                is strictly greater than this are returned. ``None``
                returns every row (initial full sync).
            filters (dict[str, Any] | None): Extra conditions applied on top, column
                name to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list
                is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``. Typically the tenant/owner scope,
                ``{"user_id": user_id}``. Do NOT pass an owner-less filter set: this
                method never scopes by itself.
            cursor (str | None): Opaque cursor from the previous page;
                ``None`` requests the first page.
            limit (int): Maximum items per page. Defaults to ``50``.
            order_by (str): Timestamp column the watermark applies to.
                Defaults to ``"updated_at"``. Must exist on the model.
            include_deleted (bool): Whether to include soft-deleted
                rows (tombstones). Defaults to ``True``. Ignored when
                the model has no ``deleted_at`` column.
            watermark_lag (timedelta): How far behind the query start
                ``server_time`` is set. Defaults to
                :data:`DEFAULT_SYNC_WATERMARK_LAG`. Must not be negative.

        Returns:
            ChangesPageDict[ModelType]: The :meth:`cursor_paginate` mapping
            (``items`` / ``next_cursor`` / ``has_more`` / ``limit``)
            plus ``server_time`` (:class:`datetime`) — the instant the
            query started minus ``watermark_lag``, to be persisted as the
            next ``since``.

        Raises:
            OrderByNotAllowedException: When ``order_by`` is not a mapped
                column on the model, or is outside ``orderable_columns`` —
                declare the watermark column there when you declare the
                set.
            PageSizeTooLargeException: When ``max_page_size`` is set and
                ``limit`` exceeds it.
            ValidationException: When ``limit`` is below 1, or when
                ``cursor`` is malformed (422,
                ``field="cursor"``).
            ValueError: When ``watermark_lag`` is negative.
        """
        if watermark_lag < timedelta(0):
            raise ValueError(
                f"watermark_lag must not be negative, got {watermark_lag!r}",
            )
        server_time = utcnow() - watermark_lag

        combined: dict[str, Any] = dict(filters or {})
        if since is not None:
            combined[f"{order_by}__gt"] = since

        base_query: Select[Any] | None = None
        if not include_deleted and hasattr(self.model, "deleted_at"):
            base_query = select(self.model).where(
                self.model.deleted_at.is_(None),  # type: ignore[attr-defined]
            )

        page = await self.cursor_paginate(
            filters=combined,
            cursor=cursor,
            limit=limit,
            order_by=order_by,
            ascending=True,
            query=base_query,
        )
        return {**page, "server_time": server_time}
