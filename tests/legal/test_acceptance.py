"""Accepting, proving it, and being asked again."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI, Header
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.legal import LegalDocuments, LegalService, make_legal_router
from tests.legal._app import (
    Acceptance,
    IntAcceptance,
    LegalIntUser,
    LegalUser,
    add_user,
)

Publish = Callable[..., Path]


@pytest.fixture
def documents(publish: Publish) -> LegalDocuments:
    """Return two documents, one version each.

    Args:
        publish (Callable[..., Path]): Writes a version file.

    Returns:
        LegalDocuments: The documents.
    """
    publish("terms", 1, "termos um")
    return LegalDocuments(publish("privacy", 1, "privacidade um"), ["terms", "privacy"])


@pytest_asyncio.fixture
async def client(
    db: AsyncDatabaseManager, documents: LegalDocuments
) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a client of an app with the legal router mounted.

    Args:
        db (AsyncDatabaseManager): The database.
        documents (LegalDocuments): The documents.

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
        make_legal_router(
            documents=documents,
            service_factory=lambda s: LegalService(
                documents, BaseRepository(s, model=Acceptance)
            ),
            session_factory=session,
            current_user_id=current_user_id,
            trusted_ip_header="x-real-ip",
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as opened:
        yield opened


async def _rows(db: AsyncDatabaseManager, model: Any = Acceptance) -> list[Any]:
    """Read every acceptance.

    Args:
        db (AsyncDatabaseManager): The database.
        model (Any): The table.

    Returns:
        list[Any]: The rows.
    """
    async with db.get_session_context() as session:
        return list(await session.scalars(select(model)))


async def test_reading_is_public(client: httpx.AsyncClient) -> None:
    """No user, and no answer for a type nobody declared."""
    response = await client.get("/api/legal/terms")
    assert response.status_code == 200
    body = response.json()
    assert (body["version"], body["content"]) == (1, "termos um")
    assert len(body["content_sha256"]) == 64

    missing = await client.get("/api/legal/cookies")
    assert (missing.status_code, missing.json()["code"]) == (
        404,
        "LEGAL_DOCUMENT_NOT_FOUND",
    )


async def test_the_whole_cycle(
    db: AsyncDatabaseManager,
    client: httpx.AsyncClient,
    documents: LegalDocuments,
    publish: Publish,
) -> None:
    """Pending, accepted, and pending again when a version file ships."""
    user_id = await add_user(db)
    me = {"X-User": str(user_id), "X-Real-IP": "203.0.113.9", "User-Agent": "A" * 900}

    before = (await client.get("/api/legal/status", headers=me)).json()
    assert before["pending"] is True
    assert [item["pending"] for item in before["items"]] == [True, True]

    first = await client.post(
        "/api/legal/terms/accept", headers=me, json={"version": 1}
    )
    again = await client.post("/api/legal/terms/accept", headers=me)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    await client.post("/api/legal/privacy/accept", headers=me)
    done = (await client.get("/api/legal/status", headers=me)).json()
    assert done["pending"] is False

    row = next(row for row in await _rows(db) if row.kind == "terms")
    assert (row.ip_address, len(row.user_agent)) == ("203.0.113.9", 255)
    assert row.content_sha256 == documents.get("terms", 1).content_sha256

    publish("terms", 2, "termos dois")
    documents.reload()
    after = (await client.get("/api/legal/status", headers=me)).json()
    assert {item["kind"]: item["pending"] for item in after["items"]} == {
        "terms": True,
        "privacy": False,
    }
    stale = await client.post(
        "/api/legal/terms/accept", headers=me, json={"version": 1}
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "LEGAL_VERSION_OUTDATED")
    assert stale.json()["details"]["version"] == 2
    assert len(await _rows(db)) == 2


async def test_a_double_tap_leaves_one_row(
    db: AsyncDatabaseManager, documents: LegalDocuments
) -> None:
    """Ten acceptances at once agree on the first one's moment."""
    user_id = await add_user(db)

    async def accept() -> Any:
        async with db.get_session_context() as session:
            return await LegalService(
                documents, BaseRepository(session, model=Acceptance)
            ).accept(user_id, "terms")

    answers = await asyncio.gather(*(accept() for _ in range(10)))

    assert len({answer.accepted_at for answer in answers}) == 1
    assert len(await _rows(db)) == 1


async def test_integer_keyed_users(
    db: AsyncDatabaseManager, documents: LegalDocuments
) -> None:
    """Accept and status with an integer key."""
    async with db.get_session_context() as session:
        user = LegalIntUser()
        session.add(user)
        await session.flush()
        service = LegalService(documents, BaseRepository(session, model=IntAcceptance))
        await service.accept(user.id, "terms", ip_address="fe80::1%" + "x" * 90)
        status = await service.status(user.id)
        user_id = user.id
    assert [item.pending for item in status.items] == [False, True]
    (row,) = await _rows(db, IntAcceptance)
    assert (row.user_id, len(row.ip_address)) == (user_id, 45)


async def test_deleting_the_user_does_not_drop_the_proof(
    db: AsyncDatabaseManager, documents: LegalDocuments
) -> None:
    """Refused by default; the project decides what to do first."""
    user_id = await add_user(db)
    async with db.get_session_context() as session:
        await LegalService(documents, BaseRepository(session, model=Acceptance)).accept(
            user_id, "terms"
        )
    with pytest.raises(IntegrityError):
        async with db.get_session_context() as session:
            await session.execute(delete(LegalUser).where(LegalUser.id == user_id))
    assert len(await _rows(db)) == 1


async def test_a_client_text_never_breaks_the_acceptance(
    db: AsyncDatabaseManager, documents: LegalDocuments
) -> None:
    """PostgreSQL refuses a NUL and a text longer than the column."""
    user_id = await add_user(db)
    async with db.get_session_context() as session:
        await LegalService(documents, BaseRepository(session, model=Acceptance)).accept(
            user_id, "terms", ip_address="1" * 60, user_agent="App\x00" + "x" * 400
        )

    async with db.get_session_context() as session:
        (row,) = list(await session.scalars(select(Acceptance)))
    assert row.user_agent == "App" + "x" * 252
    assert row.ip_address == "1" * 45


def test_the_proof_is_written_by_code_only() -> None:
    """An operator's form may not rewrite who accepted what, or when."""
    assert Acceptance.__readonly_columns__ == {
        "user_id",
        "kind",
        "version",
        "content_sha256",
        "accepted_at",
        "ip_address",
        "user_agent",
    }


def test_a_type_cannot_hide_a_route(publish: Publish) -> None:
    """``status`` is a path of the router."""
    documents = LegalDocuments(publish("status", 1, "x"), ["status"])
    anything: Any = None
    with pytest.raises(ValueError, match="status"):
        make_legal_router(
            documents=documents,
            service_factory=anything,
            session_factory=anything,
            current_user_id=anything,
        )
