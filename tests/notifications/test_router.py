"""The inbox over HTTP: paging, the badge and reading, each to its owner."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest_asyncio
from fastapi import FastAPI, Header
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.notifications import (
    NotificationInbox,
    make_notifications_router,
)
from tempest_fastapi_sdk.utils.datetime import utcnow
from tests.notifications._app import Notice, add_users


@pytest_asyncio.fixture
async def client(db: AsyncDatabaseManager) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a client of an app with the inbox router mounted.

    The ``X-User`` header stands in for authentication.

    Args:
        db (AsyncDatabaseManager): The database.

    Yields:
        httpx.AsyncClient: The client.
    """

    async def session() -> AsyncIterator[AsyncSession]:
        async with db.get_session_context() as opened:
            yield opened

    async def current_user_id(x_user: UUID = Header()) -> UUID:
        return x_user

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_notifications_router(
            inbox_factory=lambda s: NotificationInbox(BaseRepository(s, model=Notice)),
            session_factory=session,
            current_user_id=current_user_id,
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as opened:
        yield opened


async def _seed(db: AsyncDatabaseManager, user_id: Any, how_many: int) -> list[UUID]:
    """Store notifications one minute apart, oldest first.

    Args:
        db (AsyncDatabaseManager): The database.
        user_id (Any): The owner.
        how_many (int): How many.

    Returns:
        list[UUID]: Their ids, oldest first.
    """
    start = utcnow() - timedelta(hours=1)
    ids = [uuid4() for _ in range(how_many)]
    async with db.get_session_context() as session:
        await session.execute(
            insert(Notice),
            [
                {
                    "id": id_,
                    "user_id": user_id,
                    "kind": "order",
                    "title": f"n{index}",
                    "message": "m",
                    "created_at": start + timedelta(minutes=index),
                }
                for index, id_ in enumerate(ids)
            ],
        )
    return ids


async def test_page_and_unread(
    db: AsyncDatabaseManager, client: httpx.AsyncClient
) -> None:
    """Newest first; the badge counts the whole inbox, not the page."""
    owner, other = await add_users(db, None, None)
    ids = await _seed(db, owner, 3)
    await _seed(db, other, 1)
    me = {"X-User": str(owner)}

    body = (await client.get("/api/notifications?page_size=2", headers=me)).json()
    assert [item["title"] for item in body["items"]] == ["n2", "n1"]
    assert (body["total"], body["pages"], body["unread"]) == (3, 2, 3)

    first = await client.post(f"/api/notifications/{ids[0]}/read", headers=me)
    again = await client.post(f"/api/notifications/{ids[0]}/read", headers=me)
    assert first.status_code == again.status_code == 200
    assert first.json()["read_at"] == again.json()["read_at"] is not None

    unread = (await client.get("/api/notifications?unread=true", headers=me)).json()
    read = (await client.get("/api/notifications?unread=false", headers=me)).json()
    assert (unread["total"], read["total"], read["unread"]) == (2, 1, 2)
    badge = await client.get("/api/notifications/unread-count", headers=me)
    assert badge.json() == {"unread": 2}

    everything = await client.post("/api/notifications/read-all", headers=me)
    assert everything.json() == {"unread": 0}
    assert (
        await client.get(
            "/api/notifications/unread-count", headers={"X-User": str(other)}
        )
    ).json() == {"unread": 1}


async def test_someone_elses_is_a_404(
    db: AsyncDatabaseManager, client: httpx.AsyncClient
) -> None:
    """The same answer as an id that never existed, and nothing changes."""
    owner, intruder = await add_users(db, None, None)
    (id_,) = await _seed(db, owner, 1)

    for target in (id_, uuid4()):
        response = await client.post(
            f"/api/notifications/{target}/read", headers={"X-User": str(intruder)}
        )
        assert response.status_code == 404
        assert response.json()["code"] == "NOTIFICATION_NOT_FOUND"
    badge = await client.get(
        "/api/notifications/unread-count", headers={"X-User": str(owner)}
    )
    assert badge.json() == {"unread": 1}


async def test_an_empty_inbox_is_a_success(
    db: AsyncDatabaseManager, client: httpx.AsyncClient
) -> None:
    """No notification is ``200`` with an empty page."""
    (owner,) = await add_users(db, None)
    response = await client.get("/api/notifications", headers={"X-User": str(owner)})
    assert response.status_code == 200
    assert (response.json()["items"], response.json()["unread"]) == ([], 0)
