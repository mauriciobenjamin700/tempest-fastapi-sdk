"""Tests for the period filter of the admin indicator areas (#822)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, tzinfo
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import (
    AdminSite,
    DateRange,
    DateRangeError,
    DateRangeFilter,
    DateRangeProblemEnum,
    MetricsArea,
    UserModelAuthBackend,
    _routes_pages,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing import admin_login


class PeriodUser(BaseUserModel):
    __tablename__ = "admin_period_users"


SECRET = "p" * 48
TODAY = date(2026, 11, 15)


class AccessSchema(BaseModel):
    """Indicators of the access service."""

    accesses: int = Field(title="Accesses")


CALLS: list[tuple[date, date] | None] = []


class NoArgService:
    """A service whose method takes no arguments."""

    def __init__(self, session: AsyncSession) -> None:
        """Keep the session.

        Args:
            session (AsyncSession): The admin's session.
        """
        self.session = session

    async def collect(self) -> AccessSchema:
        """Record a call without a period.

        Returns:
            AccessSchema: Fixed indicators.
        """
        CALLS.append(None)
        return AccessSchema(accesses=11)


class PeriodService:
    """A service whose method takes the period."""

    def __init__(self, session: AsyncSession) -> None:
        """Keep the session.

        Args:
            session (AsyncSession): The admin's session.
        """
        self.session = session

    async def collect(self, start: date, end: date) -> AccessSchema:
        """Record the period it was called with.

        Args:
            start (date): First day.
            end (date): Last day.

        Returns:
            AccessSchema: The number of days as the indicator.
        """
        CALLS.append((start, end))
        return AccessSchema(accesses=(end - start).days + 1)


class TestDateRangeFilter:
    def test_default_is_the_last_days_including_today(self) -> None:
        """Cenário: sem query string.

        Verifica: os últimos ``default_days`` dias, hoje incluído.
        """
        period = DateRangeFilter(default_days=7).resolve(None, None, TODAY)
        assert period == DateRange(date(2026, 11, 9), TODAY)
        assert period.days == 7

    def test_empty_strings_are_absent(self) -> None:
        """Cenário: formulário enviado com os dois campos vazios.

        Verifica: cai no período padrão em vez de recusar.
        """
        period = DateRangeFilter(default_days=3).resolve("", " ", TODAY)
        assert period == DateRange(date(2026, 11, 13), TODAY)

    def test_explicit_period(self) -> None:
        """Cenário: início e fim na query string.

        Verifica: o período é o pedido, ambos inclusivos.
        """
        period = DateRangeFilter().resolve("2026-11-01", "2026-11-05", TODAY)
        assert period == DateRange(date(2026, 11, 1), date(2026, 11, 5))

    def test_missing_end_is_today_and_missing_start_follows_the_default(
        self,
    ) -> None:
        """Cenário: só um dos lados informado.

        Verifica: fim ausente é hoje; início ausente fecha um período de
        ``default_days`` dias com os dois extremos.
        """
        rule = DateRangeFilter(default_days=5)
        assert rule.resolve("2026-11-10", None, TODAY).end == TODAY
        assert rule.resolve(None, "2026-11-05", TODAY).start == date(2026, 11, 1)

    @pytest.mark.parametrize(
        ("start", "end", "problem"),
        [
            ("2026-13-01", None, DateRangeProblemEnum.INVALID_DATE),
            ("ontem", "2026-11-01", DateRangeProblemEnum.INVALID_DATE),
            ("2026-11-05", "2026-11-04", DateRangeProblemEnum.END_BEFORE_START),
            ("2026-08-17", "2026-11-15", DateRangeProblemEnum.TOO_LONG),
        ],
    )
    def test_refused_periods(
        self, start: str, end: str | None, problem: DateRangeProblemEnum
    ) -> None:
        """Cenário: data inválida, fim antes do início, período longo demais.

        Verifica: ``DateRangeError`` com o problema certo.
        """
        with pytest.raises(DateRangeError) as caught:
            DateRangeFilter(max_days=90).resolve(start, end, TODAY)
        assert caught.value.problem is problem
        assert caught.value.max_days == 90

    def test_max_days_is_inclusive(self) -> None:
        """Cenário: período com exatamente ``max_days`` dias.

        Verifica: aceito (o de ``max_days + 1`` é o recusado acima).
        """
        period = DateRangeFilter(max_days=90).resolve("2026-08-18", None, TODAY)
        assert period.days == 90

    @pytest.mark.parametrize(
        ("default_days", "max_days"), [(0, 90), (10, 9)], ids=["zero", "over-max"]
    )
    def test_construction_refuses_inconsistent_lengths(
        self, default_days: int, max_days: int
    ) -> None:
        """Cenário: padrão zero ou maior que o máximo.

        Verifica: ``ValueError`` na construção, não na primeira requisição.
        """
        with pytest.raises(ValueError, match="DateRangeFilter"):
            DateRangeFilter(default_days=default_days, max_days=max_days)


async def _app(site: AdminSite) -> tuple[FastAPI, AsyncDatabaseManager]:
    """Build an admin app with one admin user.

    Args:
        site (AdminSite): The site to mount.

    Returns:
        tuple[FastAPI, AsyncDatabaseManager]: The app and its database.
    """
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        user = PeriodUser(email="root@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        session.add(user)
        await session.commit()
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(PeriodUser),
            secret_key=SECRET,
            cookie_secure=False,
            show_metrics=False,
        )
    )
    return app, db


def _site(locale: str = "en") -> AdminSite:
    """Return a site with one area per shape.

    Args:
        locale (str): The admin locale.

    Returns:
        AdminSite: ``Plain`` (no filter) and ``Ranged`` (7 of at most 30).
    """
    return AdminSite(
        title="Transport",
        locale=locale,  # type: ignore[arg-type]
        display_timezone="America/Sao_Paulo",
        metrics_areas=[
            MetricsArea("Plain", AccessSchema, provider=NoArgService, method="collect"),
            MetricsArea(
                "Ranged",
                AccessSchema,
                provider=PeriodService,
                method="collect",
                date_range=DateRangeFilter(default_days=7, max_days=30),
            ),
        ],
    )


@pytest.fixture
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> list[tzinfo | None]:
    """Pin the router's "today" and record the zone it was asked for.

    Args:
        monkeypatch (pytest.MonkeyPatch): The patcher.

    Returns:
        list[tzinfo | None]: Zones the route asked "today" in.
    """
    zones: list[tzinfo | None] = []

    def fake_today(zone: tzinfo | None) -> date:
        """Return :data:`TODAY` and record the zone.

        Args:
            zone (tzinfo | None): The zone the route passed.

        Returns:
            date: :data:`TODAY`.
        """
        zones.append(zone)
        return TODAY

    monkeypatch.setattr(_routes_pages, "today_in", fake_today)
    CALLS.clear()
    return zones


@pytest.fixture
async def client(fixed_today: list[tzinfo | None]) -> AsyncIterator[AsyncClient]:
    """Logged-in client of the English site.

    Args:
        fixed_today (list[tzinfo | None]): Pins today.

    Yields:
        AsyncClient: The client.
    """
    app, db = await _app(_site())
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        await admin_login(http, "root@example.com", "hunter2")
        yield http
    await db.drop_tables()
    await db.disconnect()


class TestPeriodPage:
    async def test_area_without_filter_calls_the_method_without_arguments(
        self, client: AsyncClient
    ) -> None:
        """Cenário: área sem ``date_range``, mesmo com ``?start=`` na URL.

        Verifica: o método roda sem argumento e a página não tem formulário.
        """
        response = await client.get("/admin/metrics/plain?start=2026-11-01")
        assert response.status_code == 200
        assert CALLS == [None]
        assert 'name="start"' not in response.text
        assert ">11<" in response.text

    async def test_default_period_uses_today_in_the_display_timezone(
        self, client: AsyncClient, fixed_today: list[tzinfo | None]
    ) -> None:
        """Cenário: área com filtro, aberta sem query string.

        Verifica: o "hoje" vem do ``display_timezone`` do site, o service
        recebe os últimos 7 dias e o formulário mostra esse período.
        """
        response = await client.get("/admin/metrics/ranged")
        assert response.status_code == 200
        assert fixed_today == [ZoneInfo("America/Sao_Paulo")]
        assert [(date(2026, 11, 9), TODAY)] == CALLS
        assert 'name="start" value="2026-11-09"' in response.text
        assert 'name="end" value="2026-11-15"' in response.text
        assert "Dates in America/Sao_Paulo" in response.text

    async def test_query_string_period_reaches_the_service(
        self, client: AsyncClient
    ) -> None:
        """Cenário: ``?start=&end=`` na URL.

        Verifica: o service recebe exatamente esses dias, como ``date``.
        """
        response = await client.get(
            "/admin/metrics/ranged", params={"start": "2026-11-01", "end": "2026-11-03"}
        )
        assert response.status_code == 200
        assert [(date(2026, 11, 1), date(2026, 11, 3))] == CALLS
        assert ">3<" in response.text

    @pytest.mark.parametrize(
        ("params", "message"),
        [
            (
                {"start": "2026-11-05", "end": "2026-11-01"},
                "the end date is before the start date",
            ),
            ({"start": "2026-01-01", "end": "2026-11-01"}, "at most 30 days"),
            ({"start": "nope"}, "YYYY-MM-DD"),
        ],
        ids=["end-before-start", "too-long", "invalid-date"],
    )
    async def test_refused_period_renders_the_error(
        self, client: AsyncClient, params: dict[str, str], message: str
    ) -> None:
        """Cenário: período recusado.

        Verifica: 400 com a mensagem na página (não 500), o service não é
        chamado e o formulário mantém o que foi digitado.
        """
        response = await client.get("/admin/metrics/ranged", params=params)
        assert response.status_code == 400
        assert message in response.text
        assert 'role="alert"' in response.text
        assert CALLS == []
        assert f'value="{params["start"]}"' in response.text
        assert 'aria-invalid="true"' in response.text

    async def test_portuguese_labels(self, fixed_today: list[tzinfo | None]) -> None:
        """Cenário: site em ``pt-BR`` com período recusado.

        Verifica: rótulos de/até/aplicar e a mensagem de erro em português.
        """
        app, db = await _app(_site("pt-BR"))
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as http:
                await admin_login(http, "root@example.com", "hunter2")
                response = await http.get(
                    "/admin/metrics/ranged",
                    params={"start": "2026-11-05", "end": "2026-11-01"},
                )
        finally:
            await db.drop_tables()
            await db.disconnect()
        assert response.status_code == 400
        for text in (">De<", ">Até<", "Aplicar", "a data final é anterior à inicial"):
            assert text in response.text
