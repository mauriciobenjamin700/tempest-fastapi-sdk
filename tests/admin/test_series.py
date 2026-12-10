"""Tests for the series card of the admin indicator areas (#822)."""

from __future__ import annotations

import math
import re
from collections.abc import AsyncIterator
from datetime import date, timedelta
from itertools import pairwise

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRangeFilter,
    MetricsArea,
    MetricSeries,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.admin.dashboard import card_entry, card_kind
from tempest_fastapi_sdk.admin.series import MAX_TICKS, series_view, tick_indices
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_login


class SeriesUser(BaseUserModel):
    __tablename__ = "admin_series_users"


SECRET = "s" * 48
START = date(2026, 9, 1)


def _points(count: int) -> list[tuple[str | date, float]]:
    """Return ``count`` daily points with values ``1..count``.

    Args:
        count (int): Number of points.

    Returns:
        list[tuple[str | date, float]]: The points.
    """
    return [(START + timedelta(days=index), float(index + 1)) for index in range(count)]


class TestMetricSeries:
    def test_total_and_average(self) -> None:
        """Cenário: série com três valores.

        Verifica: soma e média; série vazia não tem média.
        """
        series = MetricSeries([("a", 1.0), ("b", 2.0), ("c", 6.0)])
        assert series.total == 9.0
        assert series.average == 3.0
        assert MetricSeries().average is None

    def test_rejects_unknown_kind(self) -> None:
        """Cenário: ``kind`` fora de ``line``/``bar``.

        Verifica: ``ValueError`` na construção.
        """
        with pytest.raises(ValueError, match="kind"):
            MetricSeries([("a", 1.0)], kind="pie")  # type: ignore[arg-type]

    def test_rejects_non_finite_value(self) -> None:
        """Cenário: ``NaN`` num ponto.

        Verifica: ``ValueError`` nomeando o ponto.
        """
        with pytest.raises(ValueError, match="'b'"):
            MetricSeries([("a", 1.0), ("b", math.nan)])

    def test_card_kind_is_series(self) -> None:
        """Cenário: descritor de card para uma série.

        Verifica: ``card_kind`` e ``card_entry`` discriminam ``series``.
        """
        series = MetricSeries(_points(3))
        assert card_kind(series) == "series"
        assert card_entry("x", None, series)["kind"] == "series"


class TestTicks:
    @pytest.mark.parametrize("count", [1, 2, 6, 7, 30, 31, 90])
    def test_ticks_are_bounded_and_keep_both_ends(self, count: int) -> None:
        """Cenário: de 1 a 90 pontos.

        Verifica: no máximo ``MAX_TICKS`` rótulos, crescentes, com o primeiro
        e o último ponto sempre rotulados.
        """
        indices = tick_indices(count)
        assert 1 <= len(indices) <= MAX_TICKS
        assert indices == sorted(set(indices))
        assert indices[0] == 0
        assert indices[-1] == count - 1

    def test_few_points_label_every_point(self) -> None:
        """Cenário: 5 pontos.

        Verifica: todos rotulados.
        """
        assert tick_indices(5) == [0, 1, 2, 3, 4]


class TestSeriesView:
    def test_bar_geometry_stays_in_the_box(self) -> None:
        """Cenário: 90 barras.

        Verifica: toda barra dentro de ``0..100`` e sem sobreposição; a maior
        vai até o topo útil e a base é o zero.
        """
        view = series_view(MetricSeries(_points(90), kind="bar"))
        bars = view["points"]
        assert len(bars) == 90
        for left, right in pairwise(bars):
            assert left["bar_x"] + left["bar_w"] <= right["bar_x"]
        assert bars[0]["bar_x"] >= 0
        assert bars[-1]["bar_x"] + bars[-1]["bar_w"] <= 100.0001
        assert min(bar["bar_y"] for bar in bars) == view["max_y"]
        assert all(
            math.isclose(bar["bar_y"] + bar["bar_h"], view["baseline"]) for bar in bars
        )

    def test_single_line_point_is_centered(self) -> None:
        """Cenário: um ponto numa série de linha.

        Verifica: centralizado, com marcador e sem área.
        """
        view = series_view(MetricSeries([("only", 5.0)]))
        assert view["points"][0]["x"] == 50.0
        assert view["markers"] is True
        assert view["area"] == ""

    def test_negative_values_keep_zero_inside(self) -> None:
        """Cenário: valores negativos e positivos.

        Verifica: a linha de base (zero) fica entre o topo e o fundo.
        """
        view = series_view(MetricSeries([("a", -5.0), ("b", 5.0)], kind="bar"))
        assert 0 < view["baseline"] < 100

    @pytest.mark.parametrize(
        ("locale", "short", "full"),
        [("en", "Sep 01", "2026-09-01"), ("pt-BR", "01/09", "01/09/2026")],
    )
    def test_date_labels_follow_the_locale(
        self, locale: str, short: str, full: str
    ) -> None:
        """Cenário: rótulo ``date`` em cada idioma.

        Verifica: rótulo curto no eixo e completo na tabela.
        """
        view = series_view(MetricSeries(_points(1)), locale=locale)  # type: ignore[arg-type]
        assert view["points"][0]["label"] == short
        assert view["points"][0]["full"] == full


class ChartSchema(BaseModel):
    """A schema with one series per shape."""

    bars: MetricSeries = Field(title="Accesses per day")
    trend: MetricSeries = Field(title="Revenue trend")


class ChartService:
    """Returns one point per day of the period."""

    def __init__(self, session: AsyncSession) -> None:
        """Keep the session.

        Args:
            session (AsyncSession): The admin's session.
        """
        self.session = session

    async def collect(self, start: date, end: date) -> ChartSchema:
        """Build both series over the period.

        Args:
            start (date): First day.
            end (date): Last day.

        Returns:
            ChartSchema: The series.
        """
        days = (end - start).days + 1
        points: list[tuple[str | date, float]] = [
            (start + timedelta(days=index), float(index + 1)) for index in range(days)
        ]
        return ChartSchema(
            bars=MetricSeries(points, kind="bar", unit="hits", show_total=True),
            trend=MetricSeries(points, kind="line", show_average=True),
        )


class EmptySchema(BaseModel):
    """A schema with one series."""

    nothing: MetricSeries = Field(title="Nothing yet")


class EmptyService:
    """Returns a series without points."""

    def __init__(self, session: AsyncSession) -> None:
        """Keep the session.

        Args:
            session (AsyncSession): The admin's session.
        """
        self.session = session

    def collect(self) -> EmptySchema:
        """Return the empty series.

        Returns:
            EmptySchema: No points.
        """
        return EmptySchema(nothing=MetricSeries(kind="bar"))


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Logged-in client of a site with a ranged chart area.

    Yields:
        AsyncClient: The client.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = SeriesUser(email="root@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        session.add(user)
        await session.commit()
    site = AdminSite(
        title="Transport",
        metrics_areas=[
            MetricsArea(
                "Charts",
                ChartSchema,
                provider=ChartService,
                method="collect",
                date_range=DateRangeFilter(default_days=7, max_days=90),
            ),
            MetricsArea("Empty", EmptySchema, provider=EmptyService, method="collect"),
        ],
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(SeriesUser),
            secret_key=SECRET,
            cookie_secure=False,
            show_metrics=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        await admin_login(http, "root@example.com", "hunter2")
        yield http
    await db.drop_tables()
    await db.disconnect()


def _section(html: str, title: str) -> str:
    """Return the ``<article>`` of the card titled ``title``.

    Args:
        html (str): The page.
        title (str): The card label.

    Returns:
        str: The card markup.
    """
    match = re.search(
        r'<article class="tempest-admin-card tempest-admin-card--series">\s*'
        rf'<span class="tempest-admin-card__label">{re.escape(title)}</span>'
        r".*?</article>",
        html,
        re.DOTALL,
    )
    assert match is not None, f"no series card {title!r}"
    return match.group(0)


class TestSeriesPage:
    @pytest.mark.parametrize("days", [1, 7, 90])
    async def test_chart_draws_one_mark_per_point(
        self, client: AsyncClient, days: int
    ) -> None:
        """Cenário: período de 1, 7 e 90 dias.

        Verifica: uma barra por ponto, um marcador por ponto na linha até 31
        pontos (nenhum acima), uma linha da tabela por ponto, no máximo
        ``MAX_TICKS`` rótulos no eixo e um ``aria-label`` com a contagem.
        """
        end = date(2026, 11, 30)
        start = end - timedelta(days=days - 1)
        response = await client.get(
            "/admin/metrics/charts",
            params={"start": start.isoformat(), "end": end.isoformat()},
        )
        assert response.status_code == 200
        bars = _section(response.text, "Accesses per day")
        trend = _section(response.text, "Revenue trend")
        assert bars.count('<rect class="tempest-admin-series__bar"') == days
        assert bars.count("<tr><td>") == days
        expected_dots = days if days <= 31 else 0
        assert trend.count('class="tempest-admin-series__dot"') == expected_dots
        assert ('class="tempest-admin-series__line"' in trend) is (days > 1)
        ticks = bars.count('class="tempest-admin-series__tick ')
        assert 1 <= ticks <= MAX_TICKS
        unit = "point" if days == 1 else "points"
        assert f'aria-label="Accesses per day: {days} {unit}, minimum 1' in bars
        assert "<svg" in bars and "<script" not in response.text.split("<main", 1)[-1]

    async def test_total_and_average_head_the_cards(self, client: AsyncClient) -> None:
        """Cenário: barras com ``show_total`` e linha com ``show_average``.

        Verifica: total 28 (1..7) com unidade, média 4 na outra, e nenhuma
        das duas onde não foi pedida.
        """
        response = await client.get(
            "/admin/metrics/charts", params={"start": "2026-11-01", "end": "2026-11-07"}
        )
        bars = _section(response.text, "Accesses per day")
        trend = _section(response.text, "Revenue trend")
        assert re.search(r"Total</small> <strong>28</strong> <small>hits", bars)
        assert "Average" not in bars
        assert re.search(r"Average</small> <strong>4</strong>", trend)
        assert "Total</small>" not in trend

    async def test_empty_series_says_so(self, client: AsyncClient) -> None:
        """Cenário: série sem pontos.

        Verifica: o card mostra "sem dados" e nenhum SVG.
        """
        response = await client.get("/admin/metrics/empty")
        assert response.status_code == 200
        card = _section(response.text, "Nothing yet")
        assert "No data in this period" in card
        assert "<svg" not in card
