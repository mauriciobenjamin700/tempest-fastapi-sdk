"""Product metrics by their SDK names, against the criteria of #1217.

The arithmetic, the Lua scripts and the failure handling are tested in
``tempest-common`` (``tests/metrics/test_product.py``). What is here is what the
issue asks of the SDK: the keys expire by the retention, and the daily series
goes into the admin cards as it comes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fakeredis import FakeAsyncRedis
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricCard,
    MetricsArea,
    MetricSeries,
    MetricTrend,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.metrics import (
    DEFAULT_PRODUCT_RETENTION_DAYS,
    MAX_PRODUCT_RETENTION_DAYS,
    DailyCount,
    DailySeries,
    FunnelStep,
    ProductMetrics,
)
from tempest_fastapi_sdk.testing import admin_login
from tempest_fastapi_sdk.utils import hash_client_ip, utcnow

SECRET: str = "x" * 48
"""Signing key of the admin session."""

DAY: timedelta = timedelta(days=1)


class ProductMetricsUser(BaseUserModel):
    """The admin who opens the panel."""

    __tablename__ = "product_metrics_admin_users"


class OrdersSchema(BaseModel):
    """What the metrics area draws."""

    per_day: MetricSeries = Field(title="Paid orders per day")
    trend: MetricTrend = Field(title="Paid orders in the period")


@pytest.fixture
def redis() -> FakeAsyncRedis:
    """A fresh fake Redis."""
    return FakeAsyncRedis()


@pytest.fixture
def metrics(redis: FakeAsyncRedis) -> ProductMetrics:
    """A store keeping 30 days, whose "today" does not turn during a test.

    The instant is the real one because Redis compares ``EXPIREAT`` with its own
    clock.
    """
    now = utcnow()
    return ProductMetrics(redis, retention_days=30, clock=lambda: now)


class TestRetention:
    """Every key expires at the end of its day plus the retention."""

    async def test_every_write_leaves_a_key_that_expires(
        self, redis: FakeAsyncRedis, metrics: ProductMetrics
    ) -> None:
        today = metrics.today()
        for day in (today - 10 * DAY, today):
            await metrics.count("order.paid", day)
            await metrics.unique("visit", "ana", day)
            await metrics.journey("signup.started", "ana", day)

        keys: list[str] = sorted(key.decode() for key in await redis.keys("*"))
        expires = {
            key: datetime.fromtimestamp(await redis.expiretime(key), tz=UTC)
            for key in keys
        }

        assert len(keys) == 6
        assert expires == {
            key: datetime.combine(
                date.fromisoformat(key[-10:]) + 31 * DAY,
                datetime.min.time(),
                tzinfo=UTC,
            )
            for key in keys
        }

    async def test_writing_again_does_not_postpone_it(
        self, redis: FakeAsyncRedis, metrics: ProductMetrics
    ) -> None:
        await metrics.count("order.paid")
        [key] = await redis.keys("*")
        first = await redis.expiretime(key)
        await metrics.count("order.paid")

        assert await redis.expiretime(key) == first

    async def test_a_day_past_the_retention_leaves_no_key(
        self, redis: FakeAsyncRedis, metrics: ProductMetrics
    ) -> None:
        await metrics.count("order.paid", metrics.today() - 31 * DAY)

        assert await redis.keys("*") == []

    def test_the_two_limits_are_exported(self, redis: FakeAsyncRedis) -> None:
        assert ProductMetrics(redis).retention_days == DEFAULT_PRODUCT_RETENTION_DAYS
        with pytest.raises(ValueError, match="retention_days"):
            ProductMetrics(redis, retention_days=MAX_PRODUCT_RETENTION_DAYS + 1)


class TestReadyForTheAdmin:
    """An interval read is a daily series the cards take as it comes."""

    async def test_the_interval_has_every_day_oldest_first(
        self, metrics: ProductMetrics
    ) -> None:
        today = metrics.today()
        await metrics.count("order.paid", today - 2 * DAY)
        await metrics.count("order.paid", today)
        await metrics.count("order.paid", today)

        series = await metrics.counts("order.paid", today - 2 * DAY, today)

        assert series == DailySeries(
            days=(
                DailyCount(today - 2 * DAY, 1),
                DailyCount(today - DAY, 0),
                DailyCount(today, 2),
            ),
            total=3,
        )
        assert MetricSeries(series.points).points == [
            (today - 2 * DAY, 1.0),
            (today - DAY, 0.0),
            (today, 2.0),
        ]

    async def test_two_intervals_make_a_trend(self, metrics: ProductMetrics) -> None:
        today = metrics.today()
        for day, times in ((today - DAY, 2), (today, 3)):
            for _ in range(times):
                await metrics.count("order.paid", day)

        current = await metrics.counts("order.paid", today, today)
        previous = await metrics.counts("order.paid", today - DAY, today - DAY)
        trend = MetricTrend(value=current.total, previous=previous.total)

        assert (trend.direction, trend.pct) == ("up", 50.0)

    async def test_the_visitor_of_two_days_is_one_in_the_total(
        self, metrics: ProductMetrics
    ) -> None:
        """With a fixed purpose; a date in it would make the total the sum."""
        today = metrics.today()
        for day in (today - DAY, today):
            fixed = hash_client_ip("203.0.113.45", SECRET, "visits")
            dated = hash_client_ip("203.0.113.45", SECRET, f"visits:{day}")
            assert fixed is not None
            assert dated is not None
            await metrics.unique("visit", fixed, day)
            await metrics.unique("visit.dated", dated, day)

        by_fixed = await metrics.uniques("visit", today - DAY, today)
        by_dated = await metrics.uniques("visit.dated", today - DAY, today)

        assert ([item.value for item in by_fixed.days], by_fixed.total) == ([1, 1], 1)
        assert ([item.value for item in by_dated.days], by_dated.total) == ([1, 1], 2)

    async def test_the_funnel_has_one_step_per_name(
        self, metrics: ProductMetrics
    ) -> None:
        today = metrics.today()
        for session in ("ana", "bia"):
            await metrics.journey("signup.started", session)
        await metrics.journey("signup.finished", "ana")

        assert await metrics.funnel(
            ["signup.started", "signup.finished"], today, today
        ) == [
            FunnelStep("signup.started", 2, 1.0),
            FunnelStep("signup.finished", 1, 0.5),
        ]


@pytest.fixture
async def panel(metrics: ProductMetrics) -> AsyncIterator[AsyncClient]:
    """An admin whose cards read the store, with a client already signed in."""
    today = metrics.today()
    for day, times in ((today - DAY, 2), (today, 3)):
        for _ in range(times):
            await metrics.count("order.paid", day)

    class OrdersService:
        """Builds the area from two reads of the store."""

        def __init__(self, session: AsyncSession) -> None:
            self.session = session

        async def collect(self, start: date, end: date) -> OrdersSchema:
            days = (end - start).days + 1
            current = await metrics.counts("order.paid", start, end)
            previous = await metrics.counts(
                "order.paid", start - days * DAY, start - DAY
            )
            return OrdersSchema(
                per_day=MetricSeries(current.points, kind="bar", show_total=True),
                trend=MetricTrend(value=current.total, previous=previous.total),
            )

    async def paid_today(_session: AsyncSession) -> MetricTrend:
        now = metrics.today()
        series = await metrics.counts("order.paid", now - DAY, now)
        yesterday, today_ = series.days
        return MetricTrend(value=today_.value, previous=yesterday.value)

    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = ProductMetricsUser(
            email="root@example.com", hashed_password="", is_admin=True
        )
        user.set_password("hunter2")
        session.add(user)
        await session.commit()
    app = FastAPI()
    app.include_router(
        make_admin_router(
            AdminSite(
                title="Shop",
                locale="pt-BR",
                dashboard_cards=[MetricCard("Paid today", paid_today)],
                metrics_areas=[
                    MetricsArea(
                        "Orders",
                        OrdersSchema,
                        provider=OrdersService,
                        method="collect",
                        date_range=DateRangeFilter(default_days=1, max_days=30),
                    )
                ],
            ),
            db=db,
            auth_backend=UserModelAuthBackend(ProductMetricsUser),
            secret_key=SECRET,
            cookie_secure=False,
            show_metrics=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "root@example.com", "hunter2")
        yield client
    await db.drop_tables()
    await db.disconnect()


class TestRenderedInTheAdmin:
    """The cards of a real panel, fed by the store."""

    async def test_the_dashboard_compares_today_with_yesterday(
        self, panel: AsyncClient
    ) -> None:
        response = await panel.get("/admin/")

        assert response.status_code == 200
        assert "Paid today" in response.text
        assert "tempest-admin-card__trend--up" in response.text
        assert "+50.0%" in response.text

    async def test_the_area_draws_the_series_and_the_trend_of_the_period(
        self, panel: AsyncClient, metrics: ProductMetrics
    ) -> None:
        today = metrics.today()
        response = await panel.get(
            "/admin/metrics/orders",
            params={"start": today.isoformat(), "end": today.isoformat()},
        )

        assert response.status_code == 200
        assert f"<tr><td>{today:%d/%m/%Y}</td><td>3</td></tr>" in response.text
        assert "+50.0%" in response.text
        assert "contra 2 antes" in response.text
