"""Tests for the ready-made task ranking page of the admin (#1184)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminSite,
    KeyedLatencyWindowSource,
    MetricPartition,
    MetricsArea,
    MetricSeries,
    MetricValue,
    UserModelAuthBackend,
    make_admin_router,
    task_performance_area,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.metrics import (
    LatencyRollup,
    LatencySummaryMixin,
    LatencyWindow,
    RedisLatencyStore,
    labels_match,
)
from tempest_fastapi_sdk.tasks import TaskMetrics
from tempest_fastapi_sdk.testing import admin_login

NOW: datetime = datetime(2026, 6, 10, 15, 30, tzinfo=UTC)


class TaskRankingUser(BaseUserModel):
    __tablename__ = "admin_task_ranking_users"


class TaskRankingRollupModel(BaseModel, LatencySummaryMixin):
    __tablename__ = "admin_task_ranking_rollup"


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


class _KeyedSource:
    """An in-memory :class:`KeyedLatencyWindowSource`."""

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

    async def keys(self, prefix: str = "") -> list[str]:
        """List the keys that start with ``prefix``.

        Args:
            prefix (str): Plain-text prefix.

        Returns:
            list[str]: The keys, sorted.
        """
        return sorted({w.key for w in self.held if w.key.startswith(prefix)})


def _task_source() -> _KeyedSource:
    """Two tasks in the last hours, queue waits, and an older run.

    Returns:
        _KeyedSource: The source.
    """
    recent = NOW - timedelta(hours=2)
    return _KeyedSource(
        [
            _window("tasks.send_email", recent, count=10, errors=1, ms=20.0),
            _window("tasks.build_report", recent, count=2, ms=800.0),
            _window("tasks.build_report", NOW - timedelta(days=3), count=50),
            _window(
                "tasks.wait_ms",
                recent,
                count=10,
                ms=300.0,
                labels={"task": "send_email"},
            ),
            _window(
                "tasks.schedule_delay_ms",
                recent,
                count=5,
                ms=9000.0,
                labels={"task": "nightly"},
            ),
            _window("http.request", recent, count=99),
        ]
    )


async def _collect(area: MetricsArea) -> dict[str, Any]:
    """Call the area's service and return the values by field.

    Args:
        area (MetricsArea): The area.

    Returns:
        dict[str, Any]: Field name to value.
    """
    service = area.provider(None)  # type: ignore[arg-type]
    result = await getattr(service, area.method)()
    return {name: getattr(result, name) for name in area.schema.model_fields}


@pytest.mark.asyncio
class TestTaskPerformanceArea:
    async def test_rankings_over_the_task_keys(self) -> None:
        """Cenário: duas tasks nas últimas 24 h, espera na fila e atraso do agendador.

        Esperado: só as 24 h contam; as chaves de espera e de atraso não viram
        task; ranking por p95, por volume, por falha e por espera.
        """
        values = await _collect(
            task_performance_area(_task_source(), clock=lambda: NOW)
        )
        assert values["runs"] == MetricValue(12)
        assert values["error_rate"] == MetricValue(8.3, "%")
        assert [name for name, _ in values["slowest_tasks"].segments] == [
            "build_report",
            "send_email",
        ]
        assert values["busiest_tasks"] == MetricPartition(
            [("send_email", 10.0), ("build_report", 2.0)]
        )
        assert values["failing_tasks"] == MetricPartition([("send_email", 1.0)])
        assert [name for name, _ in values["longest_waits"].segments] == ["send_email"]
        assert isinstance(values["runs_per_hour"], MetricSeries)
        assert values["runs_per_hour"].total == 12.0

    async def test_no_failure_says_so(self) -> None:
        """Cenário: execuções sem nenhuma falha.

        Esperado: o card de falhas diz "No failures", não "No data".
        """
        source = _KeyedSource([_window("tasks.a", NOW - timedelta(minutes=5))])
        values = await _collect(task_performance_area(source, clock=lambda: NOW))
        assert values["failing_tasks"] == MetricValue("No failures")
        assert values["longest_waits"] == MetricValue("No data")

    async def test_no_measurement_says_no_data_not_zero(self) -> None:
        """Cenário: nada foi medido.

        Esperado: cada card diz ``No data``.
        """
        values = await _collect(
            task_performance_area(_KeyedSource([]), clock=lambda: NOW)
        )
        assert set(values.values()) == {MetricValue("No data")}

    async def test_another_namespace(self) -> None:
        """Cenário: ``TaskMetrics(namespace="jobs")``.

        Esperado: a página lê ``jobs.*`` e ignora ``tasks.*``.
        """
        source = _KeyedSource(
            [
                _window("jobs.sync", NOW - timedelta(minutes=5), count=3),
                _window("tasks.other", NOW - timedelta(minutes=5), count=7),
            ]
        )
        area = task_performance_area(source, namespace="jobs", clock=lambda: NOW)
        values = await _collect(area)
        assert values["busiest_tasks"] == MetricPartition([("sync", 3.0)])


def test_bad_arguments_are_refused_at_build_time() -> None:
    """Cenário: ``top=0`` ou namespace vazio.

    Esperado: ``ValueError`` na construção.
    """
    with pytest.raises(ValueError, match="top"):
        task_performance_area(_KeyedSource([]), top=0)
    with pytest.raises(ValueError, match="namespace"):
        task_performance_area(_KeyedSource([]), namespace="")


@pytest.mark.asyncio
class TestRealSources:
    async def test_task_metrics_into_a_redis_latency_store(self) -> None:
        """Cenário: ``TaskMetrics`` gravando no ``RedisLatencyStore``.

        Esperado: as chaves que o ``TaskMetrics`` escreve são as que a página
        lê, inclusive a da espera na fila, que não vira task.
        """
        store = RedisLatencyStore(
            fakeredis.FakeAsyncRedis(),  # type: ignore[arg-type]
            clock=lambda: NOW.timestamp() - 30,
        )
        metrics = TaskMetrics(sink=store, prometheus=False)
        metrics.record("send_email", status="success", duration_seconds=0.02)
        metrics.record("send_email", status="error", duration_seconds=0.03)
        metrics.record_wait("send_email", wait_seconds=0.5)
        metrics.record_schedule_delay("nightly", delay_seconds=2.0)
        await store.flush()
        assert isinstance(store, KeyedLatencyWindowSource)
        values = await _collect(task_performance_area(store, clock=lambda: NOW))
        assert values["busiest_tasks"] == MetricPartition([("send_email", 2.0)])
        assert values["failing_tasks"] == MetricPartition([("send_email", 1.0)])
        assert [name for name, _ in values["longest_waits"].segments] == ["send_email"]

    async def test_a_latency_rollup_is_a_source(self) -> None:
        """Cenário: janelas de task consolidadas no banco pelo ``LatencyRollup``.

        Esperado: depois do ``flush`` o Redis não tem mais a janela e a página
        a lê do rollup.
        """
        db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
        await db.create_tables()
        clock = [datetime.now(UTC).timestamp() - 2 * 3600]
        store = RedisLatencyStore(
            fakeredis.FakeAsyncRedis(),  # type: ignore[arg-type]
            clock=lambda: clock[0],
            ttl_seconds=86400,
        )
        TaskMetrics(sink=store, prometheus=False).record(
            "send_email", status="success", duration_seconds=0.02
        )
        await store.flush()
        clock[0] = datetime.now(UTC).timestamp()
        rollup = LatencyRollup(store=store, model=TaskRankingRollupModel, db=db)
        assert await rollup.flush() == 1
        assert isinstance(rollup, KeyedLatencyWindowSource)
        from_rollup = await _collect(task_performance_area(rollup))
        from_store = await _collect(task_performance_area(store))
        assert from_rollup["busiest_tasks"] == MetricPartition([("send_email", 1.0)])
        assert from_store["runs"] == MetricValue("No data")
        await db.disconnect()


@pytest.fixture
async def task_admin_app() -> AsyncIterator[FastAPI]:
    """Yield an app whose admin mounts the task page in pt-BR.

    Yields:
        FastAPI: The app.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    async with db.get_session_context() as session:
        user = TaskRankingUser(
            email="root@example.com", hashed_password="", is_admin=True
        )
        user.set_password("hunter2")
        session.add(user)
        await session.commit()
    recent = datetime.now(UTC) - timedelta(minutes=5)
    source = _KeyedSource(
        [
            _window("tasks.send_email", recent, count=4, errors=1),
            _window("tasks.wait_ms", recent, labels={"task": "send_email"}),
        ]
    )
    site = AdminSite(
        locale="pt-BR",
        display_timezone="America/Sao_Paulo",
        metrics_areas=[task_performance_area(source)],
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(TaskRankingUser),
            secret_key="x" * 48,
        )
    )
    yield app
    await db.disconnect()


@pytest.mark.asyncio
async def test_the_page_renders_localized(task_admin_app: FastAPI) -> None:
    """Cenário: a página montada no painel em pt-BR.

    Esperado: 200, título e cards em pt-BR, sem o banner de erro.
    """
    async with AsyncClient(
        transport=ASGITransport(app=task_admin_app), base_url="https://testserver"
    ) as client:
        await admin_login(client, "root@example.com", "hunter2")
        response = await client.get("/admin/metrics/task-performance")
    assert response.status_code == 200
    assert "Tarefas em segundo plano" in response.text
    assert "Tarefas mais lentas" in response.text
    assert "send_email" in response.text
    assert "tempest-admin-flash--error" not in response.text
