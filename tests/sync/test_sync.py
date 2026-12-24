"""Push, pull and delete, one user and two."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseRepository
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.exceptions import NotFoundException
from tempest_fastapi_sdk.schemas import SyncFilterSchema
from tempest_fastapi_sdk.sync import OwnedSyncService
from tests.sync._app import (
    BatchRepository,
    BatchService,
    FarmModel,
    IntNoteModel,
    IntNoteService,
    IntNoteUpsertSchema,
    make_app,
)

ANA: UUID = uuid4()
BIA: UUID = uuid4()


@pytest_asyncio.fixture
async def client(db: AsyncDatabaseManager) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a client of the app.

    Args:
        db (AsyncDatabaseManager): The database.

    Yields:
        httpx.AsyncClient: The client.
    """
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=make_app(db)), base_url="http://test"
    ) as opened:
        yield opened


async def _push(
    client: httpx.AsyncClient, user_id: UUID, record_id: UUID, **data: Any
) -> httpx.Response:
    """Send one ``PUT``.

    Args:
        client (httpx.AsyncClient): The client.
        user_id (UUID): Who is pushing.
        record_id (UUID): The record.
        **data (Any): The payload.

    Returns:
        httpx.Response: The answer.
    """
    return await client.put(
        f"/api/batches/{record_id}", json=data, headers={"X-User": str(user_id)}
    )


class TestPush:
    async def test_repeating_it_does_not_duplicate(
        self, client: httpx.AsyncClient
    ) -> None:
        """One row, replaced; and only the writable fields are copied."""
        record_id = uuid4()
        first = await _push(client, ANA, record_id, name="a", notes="x")
        second = await _push(client, ANA, record_id, name="b", reviewed_by="me")

        assert (first.status_code, second.status_code) == (200, 200)
        body = second.json()
        assert (body["id"], body["name"], body["notes"]) == (str(record_id), "b", "")
        assert body["reviewed_by"] == "-"
        assert body["created_at"] == first.json()["created_at"]
        assert body["updated_at"] > first.json()["updated_at"]
        changes = await client.get("/api/batches/changes", headers={"X-User": str(ANA)})
        assert len(changes.json()["items"]) == 1

    async def test_a_deleted_record_comes_back(self, client: httpx.AsyncClient) -> None:
        """The push clears the tombstone and reactivates."""
        record_id, me = uuid4(), {"X-User": str(ANA)}
        await _push(client, ANA, record_id, name="a")
        await client.delete(f"/api/batches/{record_id}", headers=me)
        assert (
            await client.get(f"/api/batches/{record_id}", headers=me)
        ).status_code == 404

        back = await _push(client, ANA, record_id, name="a")

        assert (back.json()["deleted_at"], back.json()["is_active"]) == (None, True)
        assert (
            await client.get(f"/api/batches/{record_id}", headers=me)
        ).status_code == 200

    async def test_a_failure_after_the_write_undoes_it(
        self, client: httpx.AsyncClient
    ) -> None:
        """New or existing, the record is as it was before the push."""
        record_id, me = uuid4(), {"X-User": str(ANA)}
        failed = await _push(client, ANA, record_id, name="a", notes="explode")
        assert failed.json()["code"] == "EXPLODED"
        assert (
            await client.get(f"/api/batches/{record_id}", headers=me)
        ).status_code == 404

        await _push(client, ANA, record_id, name="a", notes="kept")
        await _push(client, ANA, record_id, name="b", notes="explode")
        stored = (await client.get(f"/api/batches/{record_id}", headers=me)).json()
        assert (stored["name"], stored["notes"]) == ("a", "kept")

    async def test_another_constraint_is_a_conflict(
        self, client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Only the ``id`` is resolved by the upsert, and no value is logged."""
        await _push(client, ANA, uuid4(), name="123.456.789-00")
        with caplog.at_level(logging.DEBUG, logger="tempest_fastapi_sdk"):
            response = await _push(client, ANA, uuid4(), name="123.456.789-00")
        assert response.status_code == 409
        assert "123.456.789-00" not in caplog.text + response.text


class TestColumnLimits:
    @pytest.mark.parametrize(
        ("field", "value", "details"),
        [
            ("name", "n" * 41, {"max_length": 40}),
            ("name", "a\x00b", {}),
            ("weight", 2**31, {"minimum": -(2**31), "maximum": 2**31 - 1}),
            ("weight", -(2**31) - 1, {"minimum": -(2**31), "maximum": 2**31 - 1}),
            ("tags", {"a": ["b\x00"]}, {}),
        ],
    )
    async def test_what_the_column_cannot_hold_is_a_422(
        self,
        client: httpx.AsyncClient,
        field: str,
        value: Any,
        details: dict[str, int],
    ) -> None:
        """A ``500`` tells the device to try again, for ever."""
        record_id = uuid4()

        refused = await _push(client, ANA, record_id, **{"name": "Lote", field: value})

        assert refused.status_code == 422
        body = refused.json()
        assert (body["code"], body["field"]) == ("VALIDATION_ERROR", field)
        assert body.get("details", {}) == details
        assert (await _push(client, ANA, record_id, name="n" * 40)).status_code == 200

    async def test_the_limits_themselves_fit(self, client: httpx.AsyncClient) -> None:
        """The check refuses nothing the column takes."""
        for weight in (2**31 - 1, -(2**31), None):
            pushed = await _push(
                client, ANA, uuid4(), name=f"n{weight}", weight=weight, tags={"a": [1]}
            )
            assert pushed.status_code == 200


class TestOwnership:
    async def test_another_account_reads_as_missing(
        self, client: httpx.AsyncClient
    ) -> None:
        """Every route answers what it answers for an unknown ``id``."""
        record_id, other = uuid4(), {"X-User": str(BIA)}
        await _push(client, ANA, record_id, name="a")

        for method in ("GET", "DELETE"):
            theirs = await client.request(
                method, f"/api/batches/{record_id}", headers=other
            )
            unknown = await client.request(
                method, f"/api/batches/{uuid4()}", headers=other
            )
            assert theirs.status_code == unknown.status_code == 404
            assert theirs.json() == unknown.json()
        pushed = await _push(client, BIA, record_id, name="stolen")
        assert (pushed.status_code, pushed.json()) == (404, unknown.json())
        changes = await client.get("/api/batches/changes", headers=other)
        assert changes.json()["items"] == []
        mine = await client.get(
            f"/api/batches/{record_id}", headers={"X-User": str(ANA)}
        )
        assert mine.json()["name"] == "a"

    async def test_ownership_comes_before_the_payload(
        self, client: httpx.AsyncClient
    ) -> None:
        """The validation answer would tell the ``id`` exists."""
        record_id = uuid4()
        await _push(client, ANA, record_id, name="a")
        assert (await _push(client, ANA, record_id, name="refused")).status_code == 409
        assert (await _push(client, BIA, record_id, name="refused")).status_code == 404

    async def test_references_must_be_owned(
        self, db: AsyncDatabaseManager, client: httpx.AsyncClient
    ) -> None:
        """Another account's, a deleted and an unknown one all answer 404."""
        async with db.get_session_context() as session:
            mine, theirs, gone = (
                FarmModel(owner_id=ANA),
                FarmModel(owner_id=BIA),
                FarmModel(owner_id=ANA),
            )
            gone.mark_deleted()
            session.add_all([mine, theirs, gone])
            await session.flush()
            ids = (mine.id, theirs.id, gone.id)

        accepted = await _push(client, ANA, uuid4(), name="a", farm_id=str(ids[0]))
        assert accepted.json()["farm_id"] == str(ids[0])
        for farm_id in (ids[1], ids[2], uuid4()):
            refused = await _push(client, ANA, uuid4(), name="b", farm_id=str(farm_id))
            assert refused.status_code == 404
            assert refused.json()["field"] == "farm_id"


class TestDelete:
    async def test_the_tombstone_is_pulled(self, client: httpx.AsyncClient) -> None:
        """Another device learns about it, and repeating changes nothing."""
        record_id, me = uuid4(), {"X-User": str(ANA)}
        await _push(client, ANA, record_id, name="a")
        first = await client.delete(f"/api/batches/{record_id}", headers=me)
        page = (await client.get("/api/batches/changes", headers=me)).json()
        again = await client.delete(f"/api/batches/{record_id}", headers=me)
        after = (await client.get("/api/batches/changes", headers=me)).json()

        assert (first.status_code, again.status_code) == (204, 204)
        (item,) = page["items"]
        assert item["deleted_at"] is not None
        assert item["is_active"] is False
        assert after["items"] == page["items"]
        hidden = await client.get(
            "/api/batches/changes", headers=me, params={"include_deleted": False}
        )
        assert hidden.json()["items"] == []


async def test_integer_keyed_users(db: AsyncDatabaseManager) -> None:
    """The four operations with an integer owner."""
    record_id = uuid4()
    async with db.get_session_context() as session:
        service = IntNoteService(BaseRepository(session, model=IntNoteModel))
        await service.upsert(7, record_id, IntNoteUpsertSchema(text="hi"))
        with pytest.raises(NotFoundException):
            await service.upsert(8, record_id, IntNoteUpsertSchema(text="no"))
        assert (await service.get_owned(7, record_id)).text == "hi"
        await service.delete_owned(7, record_id)
        page = await service.get_changes(7, SyncFilterSchema())
        assert [item.id for item in page.items] == [record_id]
        assert (await service.get_changes(8, SyncFilterSchema())).items == []


@pytest.mark.parametrize(
    ("attributes", "error"),
    [
        ({"writable_fields": ("name", "id")}, ValueError),
        ({"writable_fields": ("owner_id",)}, ValueError),
        ({"writable_fields": ("nome",)}, TypeError),
        ({"writable_fields": ("name",), "owner_column": "user_id"}, TypeError),
    ],
)
def test_a_wrong_declaration_is_refused(
    attributes: dict[str, Any], error: type[Exception]
) -> None:
    """Building the service names the column instead of failing on a push."""
    service: Any = type("Wrong", (BatchService,), attributes)
    session: Any = None
    with pytest.raises(error):
        service(BatchRepository(session))


def test_the_model_needs_a_tombstone() -> None:
    """Without ``SoftDeleteMixin`` a deletion would never reach a device."""

    class SyncPlainUser(BaseUserModel):
        """No ``deleted_at``."""

        __tablename__ = "sync_plain_users"

    class Service(OwnedSyncService[Any, Any, Any, Any]):
        """Declared over it."""

        writable_fields = ("email",)

    session: Any = None
    with pytest.raises(TypeError, match="SoftDeleteMixin"):
        Service(BaseRepository(session, model=SyncPlainUser))
