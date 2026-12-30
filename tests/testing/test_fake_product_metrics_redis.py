"""Tests for ``FakeProductMetricsRedis`` against ``ProductMetrics`` and real Redis."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fakeredis import FakeAsyncRedis
from tempest_common.metrics.product import (
    _COUNT_LUA,
    _READ_COUNTS_LUA,
    _READ_UNIQUES_LUA,
    _UNION_LUA,
    _UNIQUE_LUA,
)

from tempest_fastapi_sdk.metrics import (
    DailyCount,
    DailySeries,
    FunnelStep,
    LatencyRedisClient,
    ProductMetrics,
)
from tempest_fastapi_sdk.testing.fakes import FakeProductMetricsRedis
from tempest_fastapi_sdk.utils import utcnow

DAY: timedelta = timedelta(days=1)


@pytest.fixture(params=["fake", "fakeredis"])
def backend(
    request: pytest.FixtureRequest,
) -> FakeProductMetricsRedis | FakeAsyncRedis:
    """Run the same ``ProductMetrics`` behavior suite on both backends."""
    if request.param == "fake":
        return FakeProductMetricsRedis()
    return FakeAsyncRedis()


class TestContractWithRealRedis:
    """``ProductMetrics`` behaves the same on the fake as on ``fakeredis``."""

    def test_satisfies_latency_redis_client_protocol(self) -> None:
        assert isinstance(FakeProductMetricsRedis(), LatencyRedisClient)

    async def test_counts_uniques_and_funnel_match_redis(
        self, backend: FakeProductMetricsRedis | FakeAsyncRedis
    ) -> None:
        now = utcnow()
        metrics = ProductMetrics(
            backend, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        today = metrics.today()
        yesterday = today - DAY

        await metrics.count("signup", yesterday)
        await metrics.count("signup", today, amount=2)
        await metrics.unique("visitor", "hash-a", yesterday)
        await metrics.unique("visitor", "hash-a", today)
        await metrics.unique("visitor", "hash-b", today)
        await metrics.journey("start", "s1", yesterday)
        await metrics.journey("start", "s2", today)
        await metrics.journey("finish", "s1", today)

        counts = await metrics.counts("signup", yesterday, today)
        uniques = await metrics.uniques("visitor", yesterday, today)
        funnel = await metrics.funnel(["start", "finish"], yesterday, today)

        assert counts == DailySeries(
            days=(DailyCount(yesterday, 1), DailyCount(today, 2)),
            total=3,
        )
        assert uniques == DailySeries(
            days=(DailyCount(yesterday, 1), DailyCount(today, 2)),
            total=2,
        )
        assert funnel == [
            FunnelStep("start", 2, 1.0),
            FunnelStep("finish", 1, 0.5),
        ]

    async def test_empty_range_returns_zeros(
        self, backend: FakeProductMetricsRedis | FakeAsyncRedis
    ) -> None:
        now = utcnow()
        metrics = ProductMetrics(
            backend, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        today = metrics.today()
        yesterday = today - DAY

        assert await metrics.counts("missing", yesterday, today) == DailySeries(
            days=(DailyCount(yesterday, 0), DailyCount(today, 0)),
            total=0,
        )
        assert await metrics.uniques("missing", yesterday, today) == DailySeries(
            days=(DailyCount(yesterday, 0), DailyCount(today, 0)),
            total=0,
        )
        assert await metrics.funnel(["missing"], yesterday, today) == [
            FunnelStep("missing", 0, None)
        ]

    async def test_retention_expiration_matches_redis(self) -> None:
        now = utcnow()
        fake = FakeProductMetricsRedis()
        real = FakeAsyncRedis()
        fake_metrics = ProductMetrics(
            fake, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        real_metrics = ProductMetrics(
            real, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        day = fake_metrics.today()

        for metrics in (fake_metrics, real_metrics):
            await metrics.count("signup", day, amount=2)
            await metrics.unique("visitor", "hash-a", day)
            await metrics.journey("step1", "sess-1", day)

        expected = int(
            datetime.combine(
                day + 31 * DAY,
                datetime.min.time(),
                tzinfo=UTC,
            ).timestamp()
        )
        assert fake.expires_at("app:metrics", "count", "signup", day) == expected
        assert fake.expires_at("app:metrics", "unique", "visitor", day) == expected
        assert fake.expires_at("app:metrics", "step", "step1", day) == expected
        assert (
            await real.expiretime(f"app:metrics:count:signup:{day.isoformat()}")
            == expected
        )


class TestInspectionReaders:
    """Tests read counters, sets and expirations without building Redis keys."""

    async def test_readers_expose_written_state_and_safe_defaults(self) -> None:
        now = utcnow()
        redis = FakeProductMetricsRedis()
        metrics = ProductMetrics(
            redis, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        day = metrics.today()
        other = date(2026, 1, 1)

        await metrics.count("signup", day, amount=2)
        await metrics.unique("visitor", "hash-a", day)
        await metrics.journey("onboarding", "sess-1", day)

        assert redis.count("app:metrics", "signup", day) == 2
        assert redis.count("app:metrics", "signup", other) == 0
        members = redis.members("app:metrics", "visitor", day)
        assert members == {"hash-a"}
        members.add("mutated")
        assert redis.members("app:metrics", "visitor", day) == {"hash-a"}
        assert redis.members("app:metrics", "onboarding", day, kind="step") == {
            "sess-1"
        }
        assert redis.members("app:metrics", "visitor", other) == set()
        assert redis.expires_at("app:metrics", "count", "signup", other) is None

    async def test_past_retention_write_leaves_no_entry(self) -> None:
        now = utcnow()
        redis = FakeProductMetricsRedis()
        metrics = ProductMetrics(
            redis, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        old_day = metrics.today() - 31 * DAY

        await metrics.count("signup", old_day)

        assert redis.count("app:metrics", "signup", old_day) == 0
        assert redis.expires_at("app:metrics", "count", "signup", old_day) is None


class TestScriptGuards:
    """Every script constant is supported and unknown scripts fail loudly."""

    async def test_all_five_scripts_work_and_unknown_fails(self) -> None:
        redis = FakeProductMetricsRedis()
        key = "p:count:a:2026-12-26"
        ukey = "p:unique:a:2026-12-26"

        future = int(utcnow().timestamp()) + 3600
        assert await redis.eval(_COUNT_LUA, 1, key, future, "3") == 1
        assert await redis.eval(_UNIQUE_LUA, 1, ukey, future, "u1") == 1
        assert await redis.eval(_READ_COUNTS_LUA, 1, key) == ["3"]
        assert await redis.eval(_READ_UNIQUES_LUA, 1, ukey) == [1, 1]
        assert await redis.eval(_UNION_LUA, 1, ukey) == 1

        with pytest.raises(ValueError, match="unsupported ProductMetrics Lua script"):
            await redis.eval("return 42", 0)

        with pytest.raises(ValueError, match="invalid numkeys"):
            await redis.eval(_COUNT_LUA, 3, key)

    async def test_batch_matches_redis(
        self, backend: FakeProductMetricsRedis | FakeAsyncRedis
    ) -> None:
        """Cenário: ``async with metrics.batch()`` gravando count, unique e journey.
        Esperado: o fake e o ``fakeredis`` produzem os mesmos valores.
        """
        now = utcnow()
        metrics = ProductMetrics(
            backend, prefix="app:metrics", retention_days=30, clock=lambda: now
        )
        day = metrics.today()

        async with metrics.batch(strict=True) as batch:
            batch.count("visits", day, amount=4)
            batch.unique("visitor", "hash-a", day)
            batch.journey("signup.started", "sess-1", day)

        assert (await metrics.counts("visits", day, day)).total == 4
        assert (await metrics.uniques("visitor", day, day)).total == 1
        assert await metrics.funnel(["signup.started"], day, day) == [
            FunnelStep("signup.started", 1, 1.0)
        ]
