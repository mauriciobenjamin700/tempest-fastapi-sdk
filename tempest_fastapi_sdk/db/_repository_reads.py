"""Single-row lookups, listing, counting and search of the repository.

:class:`~tempest_fastapi_sdk.db.repository.BaseRepository` inherits this
unchanged; the split only keeps :mod:`tempest_fastapi_sdk.db.repository`
under the repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import (
    Any,
    List,
    cast,
)

from sqlalchemy import (
    func,
    inspect,
    select,
)
from sqlalchemy.orm import (
    InstanceState,
)
from sqlalchemy.sql.elements import ColumnElement

from tempest_fastapi_sdk.db._repository_core import _RepositoryCore
from tempest_fastapi_sdk.db._repository_types import ModelType, PrimaryKeyT, ResponseT
from tempest_fastapi_sdk.db.expressions import (
    WhereClause,
)
from tempest_fastapi_sdk.db.search import (
    ColumnRef,
    TextSearchLanguageEnum,
    TextSearchWeightEnum,
    TokenMatchEnum,
    full_text_rank,
    like_search_condition,
)
from tempest_fastapi_sdk.db.search import (
    full_text_condition as build_full_text_condition,
)


class _RepositoryReads(_RepositoryCore[ModelType, ResponseT, PrimaryKeyT]):
    """Read rows: by id, by filter, by search term, or just count them."""

    async def get(
        self,
        filters: dict[str, Any],
        for_update: bool = False,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType:
        """Return the single record matching ``filters``.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            for_update (bool): Whether to acquire a row-level lock
                (``SELECT ... FOR UPDATE``). Defaults to ``False``.
            with_ (list[str] | None): Relationship paths to eager-load
                (``selectinload``), dotted for nested relations (e.g.
                ``["author", "comments.replies"]``). Avoids the
                lazy-load ``MissingGreenlet`` error when accessing
                relationships outside the session's async context.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters`` for ``OR`` / ``NOT`` logic the dict cannot
                express.

        Returns:
            ModelType: The matching row.

        Raises:
            AppException: ``self.not_found_exception`` with the
                configured ``not_found_message`` if no record
                matches the filters.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        instance = await self.get_or_none(
            filters, for_update=for_update, with_=with_, where=where
        )
        if instance is None:
            self._raise_not_found()
        return instance

    async def get_or_none(
        self,
        filters: dict[str, Any],
        for_update: bool = False,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType | None:
        """Return the single record matching ``filters`` or ``None``.

        Unlike :meth:`get`, never raises when nothing matches.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            for_update (bool): Whether to acquire a row-level lock.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            ModelType | None: The matching row, or ``None``.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)
        query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if for_update:
            query = query.with_for_update()
        result = await self.session.execute(query)
        instance = result.unique().scalars().one_or_none()
        return cast("ModelType | None", instance)

    async def get_by_id(
        self,
        id: PrimaryKeyT,
        for_update: bool = False,
        with_: list[str] | None = None,
    ) -> ModelType:
        """Return the record with the given primary key.

        Args:
            id (PrimaryKeyT): The primary key to look up.
            for_update (bool): Whether to acquire a row-level lock.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.

        Returns:
            ModelType: The matching row.

        Raises:
            AppException: ``self.not_found_exception`` if no record
                with ``id`` exists.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        return await self.get({"id": id}, for_update=for_update, with_=with_)

    async def resolve(
        self,
        ref: PrimaryKeyT | ModelType,
        for_update: bool = False,
    ) -> ModelType:
        """Resolve an ``id``-or-instance reference to a model instance.

        Accepts either a primary key or an already-loaded model instance
        and always returns the instance. This removes the
        ``if isinstance(x, UUID): ... else: ...`` boilerplate services
        reimplement whenever a method takes ``UUID | Model``. Anything that
        is not an instance of :attr:`model` is treated as a primary key.

        When given a **detached** instance (one whose session has been
        closed — e.g. a user loaded by an auth dependency on its own
        short-lived session) it is re-attached to this repository's
        session via :meth:`AsyncSession.merge`. Returning it as-is would
        later raise ``InvalidRequestError: Instance is not persistent
        within this Session`` on the first ``commit`` / ``refresh``.
        ``merge`` issues a ``SELECT`` only when the row is not already in
        this session's identity map.

        Args:
            ref (PrimaryKeyT | ModelType): The primary key to look up, or an
                already-loaded instance to attach and return.
            for_update (bool): Whether to acquire a row-level lock when
                ``ref`` is a primary key (ignored when an instance is given).

        Returns:
            ModelType: The resolved instance, attached to this session.

        Raises:
            AppException: ``self.not_found_exception`` when ``ref`` is a
                primary key with no matching row.
        """
        if not isinstance(ref, self.model):
            return await self.get_by_id(cast("PrimaryKeyT", ref), for_update=for_update)
        if cast("InstanceState[ModelType]", inspect(ref)).detached:
            return await self.session.merge(ref)
        return ref

    async def exists(
        self,
        filters: dict[str, Any],
        where: WhereClause | None = None,
    ) -> bool:
        """Return whether at least one row matches ``filters``.

        Executes a ``SELECT 1 ... LIMIT 1`` so the row is never
        fully loaded.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            bool: ``True`` if at least one row matches.
        """
        query = select(self._id_column)
        query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        query = query.limit(1)
        result = await self.session.execute(query)
        return result.scalar() is not None

    async def exists_excluding(
        self,
        filters: dict[str, Any],
        *,
        exclude_id: PrimaryKeyT | None,
    ) -> bool:
        """Return whether another row matches ``filters``, excluding one id.

        The "is this value already taken by someone *else*?" check that
        unique-field validation needs on update — e.g. confirming a new
        email / phone / username isn't used by a different record before
        saving. When ``exclude_id`` is ``None`` (the create case, no row
        to exclude yet) it behaves exactly like :meth:`exists`.

        Args:
            filters (dict[str, Any]): Column name to the value it must match, ANDed
                together, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``. For this check the usual shape is one
                unique column, ``{"phone": "+5511..."}``.
            exclude_id (PrimaryKeyT | None): The primary key to exclude from the
                match (typically the row being updated). ``None`` excludes
                nothing.

        Returns:
            bool: ``True`` if a row other than ``exclude_id`` matches.
        """
        effective = filters if exclude_id is None else {**filters, "id__ne": exclude_id}
        return await self.exists(effective)

    async def first(
        self,
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> ModelType | None:
        """Return the first matching row or ``None``.

        Convenience wrapper around :meth:`list` for cases that only
        need one row but want to control ordering.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by: A SQLAlchemy column expression to order by.
                ``None`` keeps insertion order.
            ascending (bool): Whether to order ascending.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            ModelType | None: The first matching row, or ``None``.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())
        query = query.limit(1)
        result = await self.session.execute(query)
        instance = result.unique().scalars().one_or_none()
        return instance

    async def list(
        self,
        filters: dict[str, Any] | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: list[str] | None = None,
        where: WhereClause | None = None,
    ) -> list[ModelType]:
        """Return every record matching ``filters``.

        Returns ``[]`` (never raises) when nothing matches, in line
        with the SDK collection convention.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            order_by: A SQLAlchemy column expression (e.g.
                ``MyModel.name``). ``None`` keeps insertion order.
            ascending (bool): Whether to order ascending. Ignored
                when ``order_by`` is ``None``.
            with_ (list[str] | None): Relationship paths to eager-load;
                see :meth:`get`. Uses ``selectinload``, so N related
                rows cost one extra query, not N.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters`` for ``OR`` / ``NOT`` logic (e.g.
                ``Q(a=1) | Q(b=2)``).

        Returns:
            list[ModelType]: The matching rows.

        Raises:
            ValueError: When a ``with_`` path names a non-relationship.
        """
        query = select(self.model)

        if filters:
            query = self._apply_filters(query, filters)

        query = self._apply_where(query, where)

        if with_:
            query = query.options(*self._relationship_options(with_))

        if order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())

        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    async def search(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: List[str] | None = None,
        limit: int | None = None,
    ) -> List[ModelType]:
        """Return rows whose ``fields`` contain the search term.

        The portable layer: same behavior on PostgreSQL and SQLite, no
        index or extension required. Each whitespace-separated token is
        matched case-insensitively against every listed column, and the
        user's own ``%`` / ``_`` are escaped so they match literally.

        Returns ``[]`` when nothing matches, per the SDK collection
        convention. A blank term applies no text filter, so the result
        is whatever ``filters`` / ``where`` alone select — an empty
        search box lists rather than hides.

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search, by name or
                as mapped attributes (``UserModel.name``).
            token_match (TokenMatchEnum): Whether every token must match
                (default) or any single one is enough.
            filters (dict[str, Any] | None): Extra conditions ANDed with the search,
                column name to value, e.g. ``{"user_id": 1234, "is_active": True}``.
                A list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: A SQLAlchemy column expression. ``None`` keeps
                insertion order — this layer has no relevance score to
                order by; use :meth:`full_text_search` for that.
            ascending (bool): Order direction; ignored without
                ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        condition = like_search_condition(
            self.model,
            term,
            fields,
            token_match=token_match,
            searchable=self._searchable_columns,
        )
        return await self._run_search(
            condition,
            rank=None,
            filters=filters,
            where=where,
            order_by=order_by,
            ascending=ascending,
            with_=with_,
            limit=limit,
        )

    async def full_text_search(
        self,
        term: str,
        *,
        fields: Sequence[ColumnRef],
        language: TextSearchLanguageEnum = TextSearchLanguageEnum.PORTUGUESE,
        weights: Mapping[str, TextSearchWeightEnum] | None = None,
        token_match: TokenMatchEnum = TokenMatchEnum.ALL,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
        order_by: Any | None = None,
        ascending: bool = True,
        with_: List[str] | None = None,
        limit: int | None = None,
    ) -> List[ModelType]:
        """Return rows matching the term, ranked by relevance on PostgreSQL.

        Stems the term against ``language`` (so ``comprou`` finds
        ``comprar``), drops stop words, and accepts the syntax users
        already type in a search box — ``"exact phrase"`` and
        ``-excluded``. Results come back ordered by ``ts_rank``,
        strongest first.

        On a backend without full-text support this degrades to
        :meth:`search`: the right rows, unranked and unstemmed. Read
        :attr:`supports_full_text` when the caller needs to know which
        of the two it got.

        Args:
            term (str): The raw search term.
            fields (Sequence[ColumnRef]): Columns to search.
            language (TextSearchLanguageEnum): Stemming configuration.
            weights (Mapping[str, TextSearchWeightEnum] | None): Per-column
                weight for the score, keyed by column name; columns left
                out rank lowest. A term in a title outranking the same
                term in a body is this parameter.
            token_match (TokenMatchEnum): Used only on the fallback path;
                PostgreSQL already treats separate words as ``AND``.
            filters (dict[str, Any] | None): Extra conditions ANDed in, column name
                to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: An explicit ordering that **replaces** the
                relevance ranking. Leave it ``None`` to rank.
            ascending (bool): Direction for an explicit ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows, ranked where the backend
            can rank them.

        Raises:
            ValidationException: When ``fields`` is empty or names a
                column the model does not have, a secret column, or one
                outside ``searchable_columns``.
            ValueError: When a ``with_`` path names a non-relationship.
        """
        condition = build_full_text_condition(
            self.model,
            term,
            fields,
            language=language,
            weights=weights,
            dialect=self.dialect,
            token_match=token_match,
            searchable=self._searchable_columns,
        )
        rank = (
            None
            if order_by is not None
            else full_text_rank(
                self.model,
                term,
                fields,
                language=language,
                weights=weights,
                dialect=self.dialect,
                searchable=self._searchable_columns,
            )
        )
        return await self._run_search(
            condition,
            rank=rank,
            filters=filters,
            where=where,
            order_by=order_by,
            ascending=ascending,
            with_=with_,
            limit=limit,
        )

    async def _run_search(
        self,
        condition: ColumnElement[bool] | None,
        *,
        rank: ColumnElement[Any] | None,
        filters: dict[str, Any] | None,
        where: WhereClause | None,
        order_by: Any | None,
        ascending: bool,
        with_: List[str] | None,
        limit: int | None,
    ) -> List[ModelType]:
        """Execute a search query built by :meth:`search` or its full-text peer.

        Shared so both entry points assemble the query the same way and
        only differ in the condition and the ordering they hand in.

        Args:
            condition (ColumnElement[bool] | None): The text condition,
                or ``None`` for a blank term (no text filter applied).
            rank (ColumnElement[Any] | None): Relevance expression to
                order by, descending. ``None`` leaves ordering to
                ``order_by``.
            filters (dict[str, Any] | None): Extra conditions ANDed in, column name
                to value, e.g. ``{"user_id": 1234, "is_active": True}``. A list is
                ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>`` key
                applies an operator (``{"price__gte": 10}``); every convention is
                listed on this class. An unknown column or operator raises
                ``UnknownFilterKeyException``.
            where (WhereClause | None): A further condition ANDed in.
            order_by: Explicit ordering, applied when ``rank`` is
                ``None``.
            ascending (bool): Direction for ``order_by``.
            with_ (List[str] | None): Relationship paths to eager-load.
            limit (int | None): Cap on rows returned.

        Returns:
            List[ModelType]: The matching rows.
        """
        query = select(self.model)
        if condition is not None:
            query = query.where(condition)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        if with_:
            query = query.options(*self._relationship_options(with_))
        if rank is not None:
            query = query.order_by(rank.desc())
        elif order_by is not None:
            query = query.order_by(order_by if ascending else order_by.desc())
        if limit is not None:
            query = query.limit(limit)

        result = await self.session.execute(query)
        return list(result.unique().scalars().all())

    async def count(
        self,
        filters: dict[str, Any] | None = None,
        where: WhereClause | None = None,
    ) -> int:
        """Count the rows matching ``filters``.

        Args:
            filters (dict[str, Any] | None): Column name to the value it must match,
                ANDed together, e.g. ``{"user_id": 1234, "is_active": True}``. A
                list is ``IN``, ``None`` is ``IS NULL``, and a ``<column>__<op>``
                key applies an operator (``{"price__gte": 10}``); every convention
                is listed on this class. An unknown column or operator
                raises ``UnknownFilterKeyException``.
            where (WhereClause | None): A :class:`Q` condition tree ANDed with
                ``filters``.

        Returns:
            int: The matching row count.
        """
        query = select(func.count()).select_from(self.model)
        if filters:
            query = self._apply_filters(query, filters)
        query = self._apply_where(query, where)
        result = await self.session.execute(query)
        return result.scalar() or 0
