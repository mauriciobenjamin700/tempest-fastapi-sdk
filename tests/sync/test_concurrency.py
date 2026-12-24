"""Two pushes of the same new ``id`` at the same time.

The first holds its transaction open while the second arrives, so the order
is fixed and both outcomes are checked on each dialect. SQLite makes the
second wait for the whole database; PostgreSQL makes it wait for the row,
which is the case production has.
"""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import NotFoundException
from tests.sync._app import (
    BatchModel,
    BatchRepository,
    BatchResponseSchema,
    BatchService,
    BatchUpsertSchema,
)


async def _push(
    db: AsyncDatabaseManager, user_id: UUID, record_id: UUID, name: str
) -> BatchResponseSchema:
    """Push in a session of its own.

    Args:
        db (AsyncDatabaseManager): The database.
        user_id (UUID): Who is pushing.
        record_id (UUID): The record.
        name (str): What to write.

    Returns:
        BatchResponseSchema: The record as stored.
    """
    async with db.get_session_context() as session:
        return await BatchService(BatchRepository(session)).upsert(
            user_id, record_id, BatchUpsertSchema(name=name)
        )


async def _stored(db: AsyncDatabaseManager, record_id: UUID) -> BatchModel | None:
    """Read the row.

    Args:
        db (AsyncDatabaseManager): The database.
        record_id (UUID): The record.

    Returns:
        BatchModel | None: The row.
    """
    async with db.get_session_context() as session:
        return await session.get(BatchModel, record_id)


@pytest.mark.parametrize("commits", [True, False])
@pytest.mark.parametrize("same_owner", [True, False])
async def test_the_second_waits_for_the_first(
    db: AsyncDatabaseManager, same_owner: bool, commits: bool
) -> None:
    """The last one wins; another owner gets 404, unless the first gave up."""
    record_id, first = uuid4(), uuid4()
    second = first if same_owner else uuid4()
    async with db.get_session_context() as session:
        service = BatchService(BatchRepository(session))
        try:
            async with transaction(session):
                await service.upsert(first, record_id, BatchUpsertSchema(name="first"))
                racing = asyncio.create_task(_push(db, second, record_id, "second"))
                done, _ = await asyncio.wait({racing}, timeout=0.3)
                assert not done
                if not commits:
                    raise RuntimeError("the first device gave up")
        except RuntimeError:
            assert not commits

    if commits and not same_owner:
        with pytest.raises(NotFoundException):
            await racing
    else:
        assert (await racing).name == "second"
    row = await _stored(db, record_id)
    assert row is not None
    expected = (first, "first") if commits and not same_owner else (second, "second")
    assert (row.owner_id, row.name) == expected


async def test_a_device_sends_its_whole_queue_at_once(
    db: AsyncDatabaseManager,
) -> None:
    """Pushes and deletions of different records do not fail each other."""
    owner, records = uuid4(), [uuid4() for _ in range(8)]
    for n, record_id in enumerate(records):
        await _push(db, owner, record_id, f"n{n}")

    async def delete(record_id: UUID) -> None:
        async with db.get_session_context() as session:
            await BatchService(BatchRepository(session)).delete_owned(owner, record_id)

    await asyncio.gather(
        *(delete(record_id) for record_id in records[:4]),
        *(_push(db, owner, record_id, f"m{n}") for n, record_id in enumerate(records)),
    )
    assert {row.name for row in [await _stored(db, r) for r in records] if row} == {
        f"m{n}" for n in range(8)
    }


async def test_many_devices_at_once(db: AsyncDatabaseManager) -> None:
    """Ten pushes of two accounts leave one row, of one of them."""
    record_id, owners = uuid4(), (uuid4(), uuid4())
    results = await asyncio.gather(
        *(_push(db, owners[n % 2], record_id, f"n{n}") for n in range(10)),
        return_exceptions=True,
    )
    row = await _stored(db, record_id)
    assert row is not None
    names = {
        result.name for result in results if isinstance(result, BatchResponseSchema)
    }
    refused = [result for result in results if isinstance(result, NotFoundException)]
    assert (len(names), len(refused)) == (5, 5)
    assert row.name in names
