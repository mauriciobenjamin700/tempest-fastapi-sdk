"""Tests for the ready-made observability areas of the admin (#1168)."""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import fakeredis
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminSite,
    LatencyWindowSource,
    MetricPartition,
    MetricsArea,
    MetricSeries,
    MetricValue,
    Threshold,
    UserModelAuthBackend,
    api_history_area,
    api_performance_area,
    day_steps,
    hour_steps,
    make_admin_router,
    ranking_from_windows,
    resource_history_area,
    runtime_area,
    series_from_windows,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    LatencySummary,
    LatencySummaryMixin,
    LatencyWindow,
    RedisLatencyStore,
    labels_match,
    summarize_windows,
)
from tempest_fastapi_sdk.testing import admin_login

SAO_PAULO: ZoneInfo = ZoneInfo("America/Sao_Paulo")
NOW: datetime = datetime(2026, 6, 10, 15, 30, tzinfo=UTC)


class ObservabilityUser(BaseUserModel):
    __tablename__ = "admin_observability_users"


class ObservabilityRollupModel(BaseModel, LatencySummaryMixin):
    __tablename__ = "admin_observability_rollup"


def _window(
    key: str,
    start: datetime,
    *,
    count: int = 1,
    errors: int = 0,
    ms: float = 40.0,
    labels: dict[str, str] | None = None,
) -> LatencyWindow:
    """Build one window whose observations all take ``ms``.

    Args:
        key (str): Metric key.
        start (datetime): Window start.
        count (int): Observations.
        errors (int): Failed observations.
        ms (float): Duration of each observation.
        labels (dict[str, str] | None): Series labels.

    Returns:
        LatencyWindow: The window.
    """
    bound = next(
        (b for b in (5.0, 10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0) if ms <= b),
        float("inf"),
    )
    label = "+Inf" if bound == float("inf") else repr(bound)
    return LatencyWindow(
        key=key,
        labels=labels or {},
        start=start,
        window_seconds=60,
        count=count,
        errors=errors,
        sum_ms=ms * count,
        min_ms=ms,
        max_ms=ms,
        buckets={label: count},
    )


class _Source:
    """An in-memory :class:`LatencyWindowSource`."""

    def __init__(self, windows: list[LatencyWindow]) -> None:
        """Keep the windows.

        Args:
            windows (list[LatencyWindow]): What the source holds.
        """
        self.held: list[LatencyWindow] = windows

    async def windows(
        self,
        key: str,
        *,
        start: datetime,
        end: datetime,
        labels: Mapping[str, str] | None = None,
    ) -> list[LatencyWindow]:
        """List the windows of ``key`` in ``[start, end)``.

        Args:
            key (str): Metric key.
            start (datetime): Range start.
            end (datetime): Range end.
            labels (Mapping[str, str] | None): Required labels.

        Returns:
            list[LatencyWindow]: Matching windows.
        """
        return [
            w
            for w in self.held
            if w.key == key
            and start <= w.start < end
            and labels_match(w.labels, labels)
        ]


async def _collect(
    area: MetricsArea, start: date | None = None, end: date | None = None
) -> dict[str, Any]:
    """Call the area's service and return the values by field.

    Args:
        area (MetricsArea): The area.
        start (date | None): First day of the period.
        end (date | None): Last day of the period.

    Returns:
        dict[str, Any]: Field name to value.
    """
    service = area.provider(None)  # type: ignore[arg-type]
    method = getattr(service, area.method)
    result = await (method() if start is None else method(start=start, end=end))
    return {name: getattr(result, name) for name in area.schema.model_fields}


class TestSteps:
    def test_hour_steps_end_at_the_current_hour_in_the_zone(self) -> None:
        """Cenário: 3 horas em UTC-3.

        Esperado: três horas cheias locais, a última a atual.
        """
        steps = hour_steps(NOW, 3, SAO_PAULO)
        assert [(s.hour, s.utcoffset()) for s in steps] == [
            (10, timedelta(hours=-3)),
            (11, timedelta(hours=-3)),
            (12, timedelta(hours=-3)),
        ]

    def test_day_steps_are_inclusive(self) -> None:
        """Cenário: período de três dias.

        Esperado: os três, em ordem.
        """
        assert day_steps(date(2026, 6, 1), date(2026, 6, 3)) == [
            date(2026, 6, 1),
            date(2026, 6, 2),
            date(2026, 6, 3),
        ]


class TestSeriesFromWindows:
    def test_a_day_is_the_day_in_the_zone(self) -> None:
        """Cenário: 01:00 UTC de 10/06 é 22:00 de 09/06 em São Paulo.

        Esperado: a medição cai no dia 09, e o dia sem medição vale zero.
        """
        windows = [_window("k", datetime(2026, 6, 10, 1, tzinfo=UTC), count=3)]
        series = series_from_windows(
            windows,
            day_steps(date(2026, 6, 8), date(2026, 6, 10)),
            lambda s: float(s.count),
            SAO_PAULO,
        )
        assert series.points == [
            (date(2026, 6, 8), 0.0),
            (date(2026, 6, 9), 3.0),
            (date(2026, 6, 10), 0.0),
        ]
        assert series.kind == "bar"

    def test_hours_are_labelled_in_the_zone_and_zero_filled(self) -> None:
        """Cenário: medição às 14:10 UTC vista em UTC-3.

        Esperado: barra das 11h, as outras zeradas.
        """
        windows = [_window("k", datetime(2026, 6, 10, 14, 10, tzinfo=UTC), ms=40.0)]
        series = series_from_windows(
            windows,
            hour_steps(NOW, 3, SAO_PAULO),
            lambda s: s.p95_ms,
            SAO_PAULO,
        )
        assert [label for label, _ in series.points] == ["10h", "11h", "12h"]
        assert series.points[1][1] == pytest.approx(40.0)
        assert [series.points[0][1], series.points[2][1]] == [0.0, 0.0]

    def test_the_repeated_hour_of_a_dst_change_stays_two_bars(self) -> None:
        """Cenário: a hora repetida do fim do horário de verão em Nova York.

        Esperado: duas barras ``01h``, cada uma com a sua medição.
        """
        zone = ZoneInfo("America/New_York")
        now = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        windows = [
            _window("k", datetime(2026, 11, 1, 5, 10, tzinfo=UTC), count=1),
            _window("k", datetime(2026, 11, 1, 6, 10, tzinfo=UTC), count=2),
        ]
        series = series_from_windows(
            windows,
            hour_steps(now, 2, zone),
            lambda s: float(s.count),
            zone,
        )
        assert series.points == [("01h", 1.0), ("01h", 2.0)]


class TestRankingFromWindows:
    def test_the_largest_series_first_and_capped(self) -> None:
        """Cenário: três rotas e ``limit=2``.

        Esperado: as duas maiores, em ordem.
        """
        windows = [
            _window("k", NOW, count=n, labels={"route": route})
            for route, n in (("/a", 1), ("/b", 5), ("/c", 3))
        ]
        ranking = ranking_from_windows(
            windows,
            lambda s: float(s.count),
            lambda w: w.labels["route"],
            limit=2,
        )
        assert ranking.segments == [("/b", 5.0), ("/c", 3.0)]


class TestCountAbove:
    def test_counts_the_bands_above_a_bound(self) -> None:
        """Cenário: limite que é borda de faixa.

        Esperado: conta exata do que passou do limite.
        """
        summary = summarize_windows(
            [
                _window("k", NOW, count=2, ms=40.0),
                _window("k", NOW, count=3, ms=400.0),
                _window("k", NOW, count=1, ms=4000.0),
            ]
        )
        assert summary.count_above(50.0) == 4
        assert summary.count_above(500) == 1
        assert LatencySummary().count_above(50.0) == 0

    def test_a_threshold_inside_a_band_is_refused(self) -> None:
        """Cenário: 300 ms cai dentro da faixa 250-500.

        Esperado: ``ValueError``, porque a conta seria aproximada.
        """
        summary = summarize_windows([_window("k", NOW, ms=400.0)])
        with pytest.raises(ValueError, match="300"):
            summary.count_above(300.0)

    def test_bounds_of_another_configuration_are_refused(self) -> None:
        """Cenário: a janela tem uma faixa que ``bounds`` não declara.

        Esperado: ``ValueError``.
        """
        summary = summarize_windows([_window("k", NOW, ms=400.0)])
        with pytest.raises(ValueError, match=r"500\.0"):
            summary.count_above(100.0, bounds=(100.0, 1000.0))


def _api_source() -> _Source:
    """Return two routes of traffic in the last two hours.

    Returns:
        _Source: The source.
    """
    return _Source(
        [
            _window(
                "http.request",
                NOW - timedelta(hours=1),
                count=90,
                ms=40.0,
                labels={"method": "GET", "route": "/items"},
            ),
            _window(
                "http.request",
                NOW - timedelta(minutes=10),
                count=10,
                errors=5,
                ms=900.0,
                labels={"method": "POST", "route": "/orders"},
            ),
            _window("http.request", NOW - timedelta(days=3), count=1000),
        ]
    )


@pytest.mark.asyncio
class TestApiPerformanceArea:
    async def test_cards_series_and_rankings(self) -> None:
        """Cenário: duas rotas nas últimas 24 h e tráfego mais antigo.

        Esperado: só as 24 h contam; erro 5%; ranking por p95 com a rota
        lenta primeiro e por volume com a rápida primeiro.
        """
        area = api_performance_area(_api_source(), clock=lambda: NOW)
        values = await _collect(area)
        assert values["requests"] == MetricValue(100)
        assert values["error_rate"] == MetricValue(5.0, "%")
        assert values["slowest_routes"].segments[0][0] == "POST /orders"
        assert values["busiest_routes"] == MetricPartition(
            [("GET /items", 90.0), ("POST /orders", 10.0)]
        )
        assert isinstance(values["requests_per_hour"], MetricSeries)
        assert len(values["requests_per_hour"].points) == 24
        assert values["requests_per_hour"].total == 100.0
        assert area.slug == "api-performance"

    async def test_no_measurement_says_no_data_not_zero(self) -> None:
        """Cenário: nada foi medido.

        Esperado: cada card diz ``No data``, nenhum mostra ``0``.
        """
        values = await _collect(api_performance_area(_Source([]), clock=lambda: NOW))
        assert set(values.values()) == {MetricValue("No data")}

    async def test_the_thresholds_can_be_overridden(self) -> None:
        """Cenário: limite próprio para o p95.

        Esperado: o override vale; os demais continuam.
        """
        area = api_performance_area(
            _Source([]),
            thresholds={"p95_ms": Threshold(1, 2, lower_is_better=True)},
        )
        assert area.thresholds["p95_ms"].green == 1
        assert "error_rate" in area.thresholds
        with pytest.raises(ValueError, match="p96"):
            api_performance_area(_Source([]), thresholds={"p96": Threshold(1, 0)})

    async def test_reads_a_real_redis_latency_store(self) -> None:
        """Cenário: o ``RedisLatencyStore`` como fonte.

        Esperado: o registro feito no store aparece no card.
        """
        store = RedisLatencyStore(
            fakeredis.FakeAsyncRedis(),  # type: ignore[arg-type]
            clock=lambda: NOW.timestamp() - 30,
        )
        store.record("http.request", 12.0, labels={"method": "GET", "route": "/x"})
        await store.flush()
        values = await _collect(api_performance_area(store, clock=lambda: NOW))
        assert values["requests"] == MetricValue(1)


@pytest.mark.asyncio
class TestRuntimeArea:
    async def test_pool_loop_and_dependencies(self) -> None:
        """Cenário: pool, loop e uma dependência medidos, outra não.

        Esperado: os medidos com número, a dependência sem medição sem dado,
        timeouts zerados porque o pool foi medido.
        """
        at = NOW - timedelta(minutes=5)
        source = _Source(
            [
                _window("pool.wait", at, ms=4.0, count=10),
                _window("loop.lag", at, ms=20.0, count=10),
                _window("dep.gateway_a", at, ms=90.0, count=4, errors=1),
            ]
        )
        area = runtime_area(
            source, dependencies=["gateway_a", "gateway_b"], clock=lambda: NOW
        )
        values = await _collect(area)
        assert values["pool_wait_p95_ms"].value == pytest.approx(4.0)
        assert values["pool_timeouts"] == MetricValue(0)
        assert values["pool_hold_p95_ms"] == MetricValue("No data")
        assert values["dep_gateway_a_error_rate"] == MetricValue(25.0, "%")
        assert values["dep_gateway_b_p95_ms"] == MetricValue("No data")

    async def test_a_url_is_not_a_dependency_name(self) -> None:
        """Cenário: nome de dependência com barra.

        Esperado: ``ValueError``.
        """
        with pytest.raises(ValueError, match="logical name"):
            runtime_area(_Source([]), dependencies=["https://x"])


@pytest.mark.asyncio
class TestHistoryAreas:
    async def test_api_history_buckets_by_local_day(self) -> None:
        """Cenário: medição às 01:00 UTC lida em São Paulo.

        Esperado: conta no dia anterior local e fica fora do período que
        começa no dia UTC.
        """
        source = _Source(
            [_window("http.request", datetime(2026, 6, 10, 1, tzinfo=UTC), count=7)]
        )
        area = api_history_area(source, clock=lambda: NOW)
        bound = area.bind("pt-BR", SAO_PAULO)  # type: ignore[misc]
        values = await _collect(bound, date(2026, 6, 9), date(2026, 6, 10))
        assert values["requests_per_day"].points == [
            (date(2026, 6, 9), 7.0),
            (date(2026, 6, 10), 0.0),
        ]
        later = await _collect(bound, date(2026, 6, 10), date(2026, 6, 10))
        assert later["requests"] == MetricValue("Sem dados")

    async def test_resource_history_has_one_series_per_dependency(self) -> None:
        """Cenário: pool e dependência em um período de dois dias.

        Esperado: uma série por recurso, com um ponto por dia.
        """
        source = _Source(
            [
                _window("pool.wait", NOW - timedelta(days=1), ms=4.0),
                _window("dep.s3", NOW, ms=90.0),
            ]
        )
        area = resource_history_area(source, dependencies=["s3"])
        values = await _collect(area, date(2026, 6, 9), date(2026, 6, 10))
        assert len(values["pool_wait_p95_per_day"].points) == 2
        assert values["pool_timeouts_per_day"].total == 0.0
        assert values["dep_s3_p95_per_day"].points[1][1] == pytest.approx(90.0)
        assert values["loop_lag_p95_per_day"] == MetricValue("No data")
        assert area.date_range is not None
        assert area.date_range.max_days == 90


class TestFactoryArguments:
    def test_a_count_below_one_is_refused_at_build_time(self) -> None:
        """Cenário: ``hours=0`` e ``top=0``.

        Esperado: ``ValueError`` na construção.
        """
        with pytest.raises(ValueError, match="hours"):
            api_performance_area(_Source([]), hours=0)
        with pytest.raises(ValueError, match="top"):
            api_history_area(_Source([]), top=0)

    def test_a_page_can_be_mounted_twice_with_another_slug(self) -> None:
        """Cenário: duas páginas de API, uma para outra chave.

        Esperado: as duas entram no ``AdminSite``.
        """
        site = AdminSite(
            locale="pt-BR",
            metrics_areas=[
                api_performance_area(_Source([])),
                api_performance_area(_Source([]), key="ws.request", slug="ws"),
            ],
        )
        assert [a.slug for a in site.metrics_areas] == ["api-performance", "ws"]


class TestLocale:
    def test_the_site_localizes_the_areas_and_keeps_the_slug(self) -> None:
        """Cenário: ``AdminSite(locale="pt-BR")`` com as áreas prontas.

        Esperado: títulos em português, mesmo slug do inglês.
        """
        areas = [
            api_performance_area(_Source([])),
            runtime_area(_Source([])),
            api_history_area(_Source([])),
            resource_history_area(_Source([])),
        ]
        english = [
            (a.title, a.slug) for a in AdminSite(metrics_areas=areas).metrics_areas
        ]
        site = AdminSite(locale="pt-BR", metrics_areas=areas)
        assert [a.slug for a in site.metrics_areas] == [s for _, s in english]
        assert site.metrics_areas[0].title == "Desempenho da API"
        assert english[0][0] == "API performance"
        assert [
            a.schema.model_fields["pool_wait_p95_ms"].title
            for a in site.metrics_areas[1:2]
        ] == ["Espera no pool, p95"]

    def test_an_explicit_locale_and_title_win(self) -> None:
        """Cenário: ``locale=`` e ``title=`` passados na fábrica.

        Esperado: o site não os sobrescreve.
        """
        area = api_performance_area(_Source([]), locale="en", title="Speed")
        site = AdminSite(locale="pt-BR", metrics_areas=[area])
        assert site.metrics_areas[0].title == "Speed"
        assert site.metrics_areas[0].schema.model_fields["requests"].title == "Requests"

    def test_a_replaced_area_keeps_a_pinned_slug(self) -> None:
        """Cenário: ``dataclasses.replace`` de uma área pronta.

        Esperado: o slug fixo da fábrica é mantido.
        """
        area = api_performance_area(_Source([]))
        assert dataclasses.replace(area, title="X").slug == "api-performance"

    def test_the_stores_of_the_sdk_are_sources(self) -> None:
        """Cenário: o protocolo aceita o ``RedisLatencyStore``.

        Esperado: ``isinstance`` verdadeiro.
        """
        store = RedisLatencyStore(fakeredis.FakeAsyncRedis())  # type: ignore[arg-type]
        assert isinstance(store, LatencyWindowSource)


@pytest.fixture
async def observability_app() -> AsyncIterator[FastAPI]:
    """Yield an app whose admin mounts the four areas in pt-BR.

    Yields:
        FastAPI: The app.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    async with db.get_session_context() as session:
        user = ObservabilityUser(
            email="root@example.com", hashed_password="", is_admin=True
        )
        user.set_password("hunter2")
        session.add(user)
        await session.commit()
    source = _Source(
        [
            _window(
                "http.request",
                datetime.now(UTC) - timedelta(minutes=5),
                labels={"method": "GET", "route": "/items"},
            )
        ]
    )
    site = AdminSite(
        locale="pt-BR",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[
            api_performance_area(source),
            runtime_area(source, dependencies=["s3"]),
            api_history_area(source),
            resource_history_area(source),
        ],
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(ObservabilityUser),
            secret_key="x" * 48,
        )
    )
    yield app
    await db.disconnect()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "slug", ["api-performance", "runtime", "api-history", "resource-history"]
)
async def test_every_area_renders(observability_app: FastAPI, slug: str) -> None:
    """Cenário: cada página montada no painel.

    Esperado: 200, com cards e sem o banner de erro.
    """
    async with AsyncClient(
        transport=ASGITransport(app=observability_app), base_url="https://testserver"
    ) as client:
        await admin_login(client, "root@example.com", "hunter2")
        response = await client.get(f"/admin/metrics/{slug}")
    assert response.status_code == 200
    assert "tempest-admin-card tempest-admin-card--" in response.text
    assert "tempest-admin-flash--error" not in response.text


@pytest.mark.asyncio
async def test_a_latency_rollup_is_a_source() -> None:
    """Cenário: janelas consolidadas no banco pelo ``LatencyRollup``.

    Esperado: depois do ``flush`` o Redis não tem mais a janela e a página
    de histórico a lê do rollup.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    clock = [datetime.now(UTC).timestamp() - 2 * 3600]
    store = RedisLatencyStore(
        fakeredis.FakeAsyncRedis(),  # type: ignore[arg-type]
        clock=lambda: clock[0],
        ttl_seconds=86400,
    )
    store.record("http.request", 12.0, labels={"method": "GET", "route": "/x"})
    await store.flush()
    clock[0] = datetime.now(UTC).timestamp()
    rollup = LatencyRollup(store=store, model=ObservabilityRollupModel, db=db)
    assert await rollup.flush() == 1
    today = datetime.now(UTC).date()
    first = today - timedelta(days=1)
    from_rollup = await _collect(api_history_area(rollup), first, today)
    from_store = await _collect(api_history_area(store), first, today)
    assert from_rollup["requests"] == MetricValue(1)
    assert from_store["requests"] == MetricValue("No data")
    await db.disconnect()
