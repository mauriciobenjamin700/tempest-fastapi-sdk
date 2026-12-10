"""``cursor_paginate`` answers 422 for client mistakes (#946, #947).

#946: a cursor that does not decode used to raise ``ValueError`` and the
handler answered 500; it is client input, so it is now a
``ValidationException`` on ``field="cursor"``.

#947: the keyset ``col < :last OR (col = :last AND id < :last_id)`` never
matches ``NULL``, so a walk ordered by a nullable column lost rows —
``price`` ``30, 20, NULL, 10, NULL`` at ``limit=2`` returned three of five
on SQLite (and 500 on PostgreSQL). A nullable ``order_by`` is now refused
with ``ORDER_BY_NOT_ALLOWED``; the offset ``paginate`` keeps accepting it.
"""

from __future__ import annotations

import base64
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.exceptions import (
    OrderByNotAllowedException,
    ValidationException,
)


class CursorProbe(BaseModel):
    """Rows with a nullable column and a non-nullable one."""

    __tablename__ = "cursor_contract_probe"

    name: Mapped[str] = mapped_column(String(16))
    price: Mapped[int | None] = mapped_column(nullable=True)


def _b64(payload: object) -> str:
    """Encode ``payload`` the way :func:`encode_cursor` does.

    Args:
        payload (object): Any JSON value, valid cursor or not.

    Returns:
        str: The URL-safe base64 of its JSON, padding stripped.
    """
    raw = json.dumps(payload).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


BAD_CURSORS: list[str] = [
    "!!!",
    "eyJ2YWx1ZSI6Im5vdC1hLWRhdGUiLCJpZCI6IngifQ",
    _b64([1, 2]),
    _b64({"value": [1], "id": 1}),
    _b64({"id": 1}),
    _b64({"value": "2026-01-01T00:00:00+00:00", "id": "nope"}),
]
"""Undecodable, wrong-shape and unconvertible cursors."""


@pytest.fixture
async def repo(session: AsyncSession) -> BaseRepository[CursorProbe]:
    """Return a repository with the issue's five rows.

    Args:
        session (AsyncSession): The suite's session.

    Returns:
        BaseRepository[CursorProbe]: The repository under test.
    """
    repository: BaseRepository[CursorProbe] = BaseRepository(
        session,
        model=CursorProbe,
    )
    for name, price in [("a", 30), ("b", 20), ("c", None), ("d", 10), ("e", None)]:
        await repository.add(CursorProbe(name=name, price=price))
    return repository


class TestInvalidCursor:
    """#946."""

    @pytest.mark.parametrize("cursor", BAD_CURSORS)
    async def test_raises_validation_exception_on_cursor(
        self,
        repo: BaseRepository[CursorProbe],
        cursor: str,
    ) -> None:
        with pytest.raises(ValidationException) as caught:
            await repo.cursor_paginate(cursor=cursor)

        assert caught.value.status_code == 422
        assert caught.value.code == "VALIDATION_ERROR"
        assert caught.value.field == "cursor"
        assert caught.value.message == "Invalid cursor"

    @pytest.mark.parametrize("cursor", BAD_CURSORS)
    def test_http_response_is_422(self, db: AsyncDatabaseManager, cursor: str) -> None:
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/items")
        async def items(cursor: str) -> dict[str, int]:
            async with db.get_session_context() as session:
                page = await BaseRepository(session, model=CursorProbe).cursor_paginate(
                    cursor=cursor,
                )
            return {"count": len(page["items"])}

        with TestClient(app) as client:
            response = client.get("/items", params={"cursor": cursor})

        assert response.status_code == 422
        assert response.json() == {
            "detail": "Invalid cursor",
            "code": "VALIDATION_ERROR",
            "details": {},
            "field": "cursor",
        }


class TestNullableOrderColumn:
    """#947."""

    async def test_nullable_column_is_refused(
        self,
        repo: BaseRepository[CursorProbe],
    ) -> None:
        with pytest.raises(OrderByNotAllowedException) as caught:
            await repo.cursor_paginate(order_by="price", limit=2)

        assert caught.value.status_code == 422
        assert caught.value.code == "ORDER_BY_NOT_ALLOWED"
        assert caught.value.details == {"order_by": "price", "reason": "nullable"}

    async def test_declared_allowed_lists_only_non_nullable(
        self,
        session: AsyncSession,
    ) -> None:
        repository: BaseRepository[CursorProbe] = BaseRepository(
            session,
            model=CursorProbe,
            orderable_columns={"price", "name", "created_at"},
        )

        with pytest.raises(OrderByNotAllowedException) as caught:
            await repository.cursor_paginate(order_by="price")

        assert caught.value.details["allowed"] == ["created_at", "name"]

    @pytest.mark.parametrize("order_by", ["created_at", "id", "name"])
    async def test_non_nullable_walk_sees_every_row(
        self,
        repo: BaseRepository[CursorProbe],
        order_by: str,
    ) -> None:
        seen: list[str] = []
        cursor: str | None = None
        while True:
            page = await repo.cursor_paginate(order_by=order_by, cursor=cursor, limit=2)
            seen += [row.name for row in page["items"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break

        assert sorted(seen) == ["a", "b", "c", "d", "e"]

    async def test_offset_paginate_still_orders_by_nullable(
        self,
        repo: BaseRepository[CursorProbe],
    ) -> None:
        page = await repo.paginate(order_by="price", page=1, page_size=10)

        assert len(page["items"]) == 5
