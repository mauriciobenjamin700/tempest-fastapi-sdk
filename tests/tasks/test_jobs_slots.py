"""Tests for ``JobStore(slots=...)``: one slot per job, given back at the end.

The limiter is the real :class:`OwnerSlotLimiter` over ``fakeredis``, so the
Lua scripts run. ``protocol=2`` because the scripts read ``WITHSCORES`` as a
flat list. The database is a file for the reason ``test_jobs.py`` gives: the
tests need connections that see each other's rows.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
import pytest_asyncio
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import event, inspect, update

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.db import AsyncDatabaseManager
from tempest_fastapi_sdk.exceptions import (
    JobOwnerLimitException,
    TooManyRequestsException,
)
from tempest_fastapi_sdk.tasks import (
    BaseJobModel,
    JobAlreadyFinishedError,
    JobCancelledError,
    JobSlotMixin,
    JobStatusEnum,
    JobStore,
    OwnerSlotLimiter,
    Phase,
    PhasePlan,
    ProgressTracker,
    _job_slots,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

OWNER: str = "user:42"
LIMIT: int = 2
TTL_SECONDS: float = 600.0


class _SlotJobModel(JobSlotMixin, BaseJobModel):
    """A job table that opted into the token column."""

    __tablename__ = "test_slot_jobs"


class _PlainJobModel(BaseJobModel):
    """A job table from before the feature."""

    __tablename__ = "test_slot_plain_jobs"


class _Slots(OwnerSlotLimiter):
    """The real limiter, able to go down and to say what it was asked."""

    down: bool = False
    hang: bool = False
    renewed: list[str]
    released: list[str]
    on_release: Callable[[str], Awaitable[None]] | None = None

    async def _answer(self) -> None:
        """Fail or hang the way an unreachable Redis does."""
        if self.hang:
            await asyncio.Event().wait()
        if self.down:
            raise RedisConnectionError("redis is down")

    async def acquire(self, owner: str, /) -> str | None:
        await self._answer()
        return await super().acquire(owner)

    async def renew(self, token: str, /) -> bool:
        self.renewed.append(token)
        await self._answer()
        return await super().renew(token)

    async def release(self, token: str, /) -> bool:
        self.released.append(token)
        if self.on_release is not None:
            await self.on_release(token)
        await self._answer()
        return await super().release(token)

    async def used(self) -> int:
        """How many slots the owner holds in Redis."""
        return int(await self.client.zcard(f"{self.prefix}{OWNER}"))  # type: ignore[attr-defined]

    async def left_ms(self) -> int:
        """How long the owner's last slot still lives."""
        return int(await self.client.pttl(f"{self.prefix}{OWNER}"))  # type: ignore[attr-defined]

    async def age(self) -> None:
        """Leave the owner's slots with one second of life."""
        key = f"{self.prefix}{OWNER}"
        client: FakeAsyncRedis = self.client  # type: ignore[assignment]
        seconds, micros = await client.time()
        soon = seconds * 1000 + micros // 1000 + 1000
        for member in await client.zrange(key, 0, -1):
            await client.zadd(key, {member: soon})
        await client.pexpire(key, 1000)


@pytest_asyncio.fixture
async def db(tmp_path: Path) -> AsyncGenerator[AsyncDatabaseManager]:
    """A file-backed database with both job tables."""
    manager = AsyncDatabaseManager(f"sqlite+aiosqlite:///{tmp_path / 'slots.db'}")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


@pytest_asyncio.fixture
async def slots() -> AsyncGenerator[_Slots]:
    """A limiter of two jobs per owner."""
    client = FakeAsyncRedis(protocol=2)
    limiter = _Slots(client, limit=LIMIT, ttl_seconds=TTL_SECONDS)
    limiter.renewed = []
    limiter.released = []
    yield limiter
    await client.aclose()


@pytest.fixture
def store(db: AsyncDatabaseManager, slots: _Slots) -> JobStore[_SlotJobModel]:
    """A store that counts jobs per owner."""
    return JobStore(db, model=_SlotJobModel, stale_after=60.0, slots=slots)


async def _running(store: JobStore[_SlotJobModel], *, max_attempts: int = 3) -> UUID:
    """Enqueue and claim one job of the owner."""
    job = await store.enqueue("export", owner=OWNER, max_attempts=max_attempts)
    assert await store.claim(job.id) is not None
    return job.id


async def _make_stale(db: AsyncDatabaseManager) -> None:
    """Backdate every running job past ``stale_after``."""
    async with db.get_session_context() as session:
        await session.execute(
            update(_SlotJobModel).values(started_at=utcnow() - timedelta(hours=1)),
        )


class TestConstruction:
    def test_a_model_without_the_column_is_refused(
        self, db: AsyncDatabaseManager, slots: _Slots
    ) -> None:
        with pytest.raises(TypeError, match=r"_PlainJobModel.*JobSlotMixin"):
            JobStore(db, model=_PlainJobModel, slots=slots)

    def test_the_mixin_adds_one_nullable_column(self) -> None:
        added = set(inspect(_SlotJobModel).column_attrs.keys()) - set(
            inspect(_PlainJobModel).column_attrs.keys(),
        )

        assert added == {"slot_token"}
        assert _SlotJobModel.__table__.c.slot_token.nullable


class TestWithoutALimiter:
    async def test_the_statements_do_not_name_the_column(
        self, db: AsyncDatabaseManager
    ) -> None:
        """A table with no such column keeps working through every path."""
        statements: list[str] = []
        store = JobStore(db, model=_PlainJobModel, stale_after=60.0)

        @event.listens_for(db.engine.sync_engine, "before_cursor_execute")
        def _record(*args: object) -> None:
            statements.append(str(args[2]))

        done = await store.enqueue("export")
        await store.claim(done.id)
        await store.report_progress(done.id, progress=0.5)
        assert await store.is_cancelled(done.id) is False
        await store.succeed(done.id)
        cancelled = await store.enqueue("export")
        await store.cancel(cancelled.id)
        await store.reclaim_stale()

        assert statements
        assert not [sql for sql in statements if "slot_token" in sql]

    async def test_owner_without_a_limiter_is_refused(
        self, db: AsyncDatabaseManager
    ) -> None:
        """Accepting it would look like a limit that is not there."""
        store = JobStore(db, model=_SlotJobModel)

        with pytest.raises(ValueError, match="slots"):
            await store.enqueue("export", owner=OWNER)

    async def test_a_project_column_of_the_same_name_stays_writable(
        self, db: AsyncDatabaseManager
    ) -> None:
        store = JobStore(db, model=_SlotJobModel)
        job = await store.enqueue("export")

        closed = await store.succeed(job.id, values={"slot_token": "mine"})

        assert closed.slot_token == "mine"


class TestEnqueue:
    async def test_the_token_is_kept_on_the_row(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job = await store.enqueue("export", owner=OWNER)

        token = (await store.get(job.id)).slot_token
        assert token is not None
        assert token.endswith(OWNER)
        assert await slots.used() == 1

    async def test_the_owner_is_required(self, store: JobStore[_SlotJobModel]) -> None:
        with pytest.raises(ValueError, match="owner"):
            await store.enqueue("export")

    async def test_a_refused_owner_writes_no_row(
        self, store: JobStore[_SlotJobModel]
    ) -> None:
        for _ in range(LIMIT):
            await store.enqueue("export", owner=OWNER)

        with pytest.raises(JobOwnerLimitException):
            await store.enqueue("export", owner=OWNER)

        assert len(await store.list_recent()) == LIMIT
        assert await store.enqueue("export", owner="user:7")

    async def test_concurrent_enqueues_never_pass_the_limit(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        results = await asyncio.gather(
            *(store.enqueue("export", owner=OWNER) for _ in range(12)),
            return_exceptions=True,
        )

        refused = [r for r in results if isinstance(r, JobOwnerLimitException)]
        assert len(refused) == 12 - LIMIT
        assert len(await store.list_recent()) == LIMIT
        assert await slots.used() == LIMIT

    async def test_a_failed_insert_gives_the_slot_back(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
    ) -> None:
        await db.drop_tables()

        with pytest.raises(Exception, match="no such table"):
            await store.enqueue("export", owner=OWNER)

        assert await slots.used() == 0

    async def test_a_cancelled_insert_gives_the_slot_back(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def _cancelled(*args: object, **kwargs: object) -> _SlotJobModel:
            raise asyncio.CancelledError

        monkeypatch.setattr(_SlotJobModel, "new_job", _cancelled)

        with pytest.raises(asyncio.CancelledError):
            await store.enqueue("export", owner=OWNER)

        assert await slots.used() == 0

    async def test_redis_down_refuses_the_job(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        """The client's own error, and no uncounted row."""
        slots.down = True

        with pytest.raises(RedisConnectionError):
            await store.enqueue("export", owner=OWNER)

        assert await store.list_recent() == []

    async def test_it_answers_429(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        app = FastAPI()
        register_exception_handlers(app)

        @app.post("/exports")
        async def _create() -> None:
            raise JobOwnerLimitException()

        response = TestClient(app).post("/exports")

        assert issubclass(JobOwnerLimitException, TooManyRequestsException)
        assert response.status_code == 429
        assert response.json()["code"] == "JOB_OWNER_LIMIT_REACHED"


class TestTheSlotComesBack:
    """Every way out of ``QUEUED``/``RUNNING`` frees exactly one slot."""

    async def test_succeed(self, store: JobStore[_SlotJobModel], slots: _Slots) -> None:
        await store.succeed(await _running(store))

        assert await slots.used() == 0

    async def test_fail(self, store: JobStore[_SlotJobModel], slots: _Slots) -> None:
        await store.fail(await _running(store), "no audio track")

        assert await slots.used() == 0

    async def test_cancel_of_a_queued_job(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job = await store.enqueue("export", owner=OWNER)

        await store.cancel(job.id)

        assert await slots.used() == 0

    async def test_cancel_of_a_running_job(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        """Freed by the cancel, once; the worker's late close frees nothing."""
        job_id = await _running(store)
        await store.enqueue("export", owner=OWNER)

        await store.cancel(job_id)
        assert await slots.used() == 1
        with pytest.raises(JobCancelledError):
            await store.succeed(job_id)

        assert await slots.used() == 1
        assert len(slots.released) == 1

    async def test_reclaim_giving_up(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
    ) -> None:
        job_id = await _running(store, max_attempts=1)
        await _make_stale(db)

        assert (await store.reclaim_stale()).failed == [job_id]

        assert await slots.used() == 0

    async def test_the_second_close_does_not_release_again(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job_id = await _running(store)
        results = await asyncio.gather(
            *(store.succeed(job_id) for _ in range(5)),
            return_exceptions=True,
        )

        lost = [r for r in results if isinstance(r, JobAlreadyFinishedError)]
        assert len(lost) == 4
        assert len(slots.released) == 1

    async def test_a_new_job_fits_after_the_release(
        self, store: JobStore[_SlotJobModel]
    ) -> None:
        job_id = await _running(store)
        await store.enqueue("export", owner=OWNER)
        await store.succeed(job_id)

        assert await store.enqueue("export", owner=OWNER)

    async def test_the_new_status_is_durable_before_the_release(
        self, store: JobStore[_SlotJobModel], slots: _Slots, db: AsyncDatabaseManager
    ) -> None:
        """Another connection already reads the terminal status by then."""
        seen: list[str] = []
        jobs = {
            "done": await _running(store),
            "cancelled": (await store.enqueue("export", owner=OWNER)).id,
        }

        async def _read(token: str) -> None:
            for job in await store.list_recent():
                if job.slot_token == token:
                    seen.append(job.status)

        slots.on_release = _read
        await store.succeed(jobs["done"])
        await store.cancel(jobs["cancelled"])
        await _running(store, max_attempts=1)
        await _make_stale(db)
        await store.reclaim_stale()

        assert seen == ["done", "cancelled", "failed"]

    async def test_the_store_owns_the_column(
        self, store: JobStore[_SlotJobModel]
    ) -> None:
        job_id = await _running(store)

        with pytest.raises(ValueError, match="slot_token"):
            await store.succeed(job_id, values={"slot_token": None})


class TestTheSlotStays:
    async def test_a_requeued_job_keeps_its_slot_renewed(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
    ) -> None:
        job_id = await _running(store)
        await _make_stale(db)
        await slots.age()

        assert (await store.reclaim_stale()).requeued == [job_id]

        assert slots.released == []
        assert await slots.used() == 1
        assert await slots.left_ms() > 500_000

    async def test_claim_renews(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job = await store.enqueue("export", owner=OWNER)
        await slots.age()

        await store.claim(job.id)

        assert await slots.left_ms() > 500_000

    async def test_redispatch_renews(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
    ) -> None:
        await store.enqueue("export", owner=OWNER)
        async with db.get_session_context() as session:
            await session.execute(
                update(_SlotJobModel).values(updated_at=utcnow() - timedelta(hours=1)),
            )
        await slots.age()

        async def _send(job: _SlotJobModel) -> None:
            """Accept the job, as a broker would."""

        assert len(await store.redispatch_queued(_send, older_than=60.0)) == 1

        assert await slots.left_ms() > 500_000

    async def test_the_cancellation_poll_renews(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job_id = await _running(store)
        await slots.age()

        assert await store.is_cancelled(job_id) is False

        assert await slots.left_ms() > 500_000

    async def test_reported_progress_renews(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        """Even a tick that does not move the bar proves the worker is alive."""
        job_id = await _running(store)
        await store.report_progress(job_id, progress=0.5)
        await slots.age()

        assert await store.report_progress(job_id, progress=0.5) is False

        assert await slots.left_ms() > 500_000

    async def test_a_job_longer_than_the_ttl_keeps_its_slot(
        self, db: AsyncDatabaseManager, slots: _Slots
    ) -> None:
        slots.ttl_seconds = 1.0
        store = JobStore(db, model=_SlotJobModel, slots=slots)
        job_id = await _running(store)
        tracker = ProgressTracker(
            store,
            job_id,
            plan=PhasePlan([Phase("render", weight=1.0, seconds=1.0)]),
            interval=0.05,
        )

        await tracker.run("render", asyncio.sleep(2.0))

        assert await slots.used() == 1

    async def test_a_finished_job_is_not_renewed(
        self, store: JobStore[_SlotJobModel], slots: _Slots
    ) -> None:
        job_id = await _running(store)
        await store.succeed(job_id)
        slots.renewed.clear()

        await store.is_cancelled(job_id)
        await store.report_progress(job_id, progress=0.9)

        assert slots.renewed == []

    async def test_a_claim_after_the_slot_ran_out_is_logged(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """The job runs: another one may have its place, but it was accepted."""
        job = await store.enqueue("export", owner=OWNER)
        assert job.slot_token is not None
        await slots.release(job.slot_token)

        with caplog.at_level(logging.WARNING):
            assert await store.claim(job.id) is not None

        assert "ttl_seconds" in caplog.text
        assert OWNER not in caplog.text


class TestRedisDown:
    """Redis is not what decides whether a job finished."""

    @pytest.mark.parametrize("how", ["down", "hang"])
    async def test_every_transition_still_happens(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        how: str,
    ) -> None:
        monkeypatch.setattr(_job_slots, "SLOT_CALL_TIMEOUT_SECONDS", 0.05)
        slots.limit = 3
        done, cancelled, stale = [
            (await store.enqueue("export", owner=OWNER, max_attempts=1)).id
            for _ in range(3)
        ]
        setattr(slots, how, True)

        with caplog.at_level(logging.WARNING):
            assert await store.claim(done) is not None
            assert await store.report_progress(done, progress=0.5) is True
            assert await store.is_cancelled(done) is False
            await store.succeed(done)
            assert await store.cancel(cancelled) is not None
            await store.claim(stale)
            await _make_stale(db)
            assert (await store.reclaim_stale()).failed == [stale]

        statuses = {job.id: job.status for job in await store.list_recent()}
        assert statuses == {
            done: JobStatusEnum.DONE.value,
            cancelled: JobStatusEnum.CANCELLED.value,
            stale: JobStatusEnum.FAILED.value,
        }
        assert "could not release" in caplog.text
        assert OWNER not in caplog.text

    async def test_a_sweep_stops_asking_after_the_first_failure(
        self,
        store: JobStore[_SlotJobModel],
        slots: _Slots,
        db: AsyncDatabaseManager,
    ) -> None:
        """One timeout for the sweep, not one per row."""
        for _ in range(LIMIT):
            await _running(store, max_attempts=1)
        await _make_stale(db)
        slots.down = True

        assert len((await store.reclaim_stale()).failed) == LIMIT

        assert len(slots.released) == 1
