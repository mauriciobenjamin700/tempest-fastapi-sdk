"""Offline tests for ``GmapsScraperClient``, ``parse_gmaps_csv`` and its fake."""

from __future__ import annotations

import csv
import inspect
import io
import json
import logging
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.exceptions import GmapsScraperJobError, default_message_catalog
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema
from tempest_fastapi_sdk.integrations.places.gmaps_scraper import (
    BR_STATE_NAME_TO_UF,
    GMAPS_SCRAPER_SOURCE,
    MIN_GMAPS_MAX_TIME_SECONDS,
    GmapsScraperClient,
    gmaps_scraper_http_client,
    parse_gmaps_csv,
)
from tempest_fastapi_sdk.testing import FakeGmapsScraperClient as TopLevelFake
from tempest_fastapi_sdk.testing.fakes import FakeGmapsScraperClient

TERESINA: Coordinate = Coordinate(latitude=-5.0892, longitude=-42.8019)
FAR_AWAY: Coordinate = Coordinate(latitude=-23.5505, longitude=-46.6333)

CSV_COLUMNS: tuple[str, ...] = (
    "place_id",
    "title",
    "category",
    "categories",
    "address",
    "complete_address",
    "latitude",
    "longitude",
    "phone",
    "website",
    "review_rating",
)


def _make_csv(rows: list[dict[str, str]], *, bom: bool = False) -> str:
    """Serialize rows into a gosom-shaped CSV string."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({col: row.get(col, "") for col in CSV_COLUMNS})
    content = buf.getvalue()
    return f"\ufeff{content}" if bom else content


SAMPLE_CSV: str = _make_csv(
    [
        {
            "place_id": "ChIJ-padaria-1",
            "title": "Padaria Central",
            "category": "Padaria",
            "categories": '["Padaria", "Café"]',
            "address": "Av. Homero Castelo Branco, 100 - Fátima, Teresina - PI",
            "complete_address": json.dumps(
                {
                    "borough": "Fátima",
                    "street": "Av. Homero Castelo Branco, 100",
                    "city": "Teresina",
                    "postal_code": "64049-400",
                    "state": "Piauí",
                    "country": "BR",
                }
            ),
            "latitude": "-5.0892",
            "longitude": "-42.8019",
            "phone": "(86)99407-0266",
            "website": "https://padariacentral.example.com",
            "review_rating": "4.8",
        }
    ]
)


class TestHttpClientFactory:
    """``gmaps_scraper_http_client`` validates URL/timeout and merges headers."""

    def test_rejects_empty_base_url(self) -> None:
        with pytest.raises(ValueError, match="base_url"):
            gmaps_scraper_http_client("")
        with pytest.raises(ValueError, match="base_url"):
            gmaps_scraper_http_client("   ")

    def test_rejects_non_positive_timeout(self) -> None:
        with pytest.raises(ValueError, match="timeout"):
            gmaps_scraper_http_client("http://gmaps-scraper:8080", timeout=0.0)
        with pytest.raises(ValueError, match="timeout"):
            gmaps_scraper_http_client("http://gmaps-scraper:8080", timeout=-5.0)

    async def test_sets_accept_and_extra_headers(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={"ok": True})

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            timeout=15.0,
            extra_headers={"X-Service": "catalog"},
            transport=httpx.MockTransport(handler),
        )
        try:
            await http.get("/health")
        finally:
            await http.aclose()

        assert len(captured) == 1
        assert captured[0].headers["accept"] == "application/json"
        assert captured[0].headers["x-service"] == "catalog"


class TestBuildJobHardening:
    """``build_job`` enforces fast_mode=True, email=False, no proxies and >=180s."""

    def test_builds_hardened_payload_with_nanoseconds(self) -> None:
        payload = GmapsScraperClient.build_job(
            TERESINA,
            keywords=["padaria", "farmácia"],
            radius_m=1200,
            zoom=16,
            depth=2,
            lang="pt",
            max_time_seconds=240,
        )

        assert payload["fast_mode"] is True
        assert payload["email"] is False
        assert "proxies" not in payload
        assert "proxy" not in payload
        assert payload["keywords"] == ["padaria", "farmácia"]
        assert payload["radius"] == 1200
        assert payload["zoom"] == 16
        assert payload["depth"] == 2
        assert payload["lang"] == "pt"
        assert payload["lat"] == str(TERESINA.latitude)
        assert payload["lon"] == str(TERESINA.longitude)
        assert payload["max_time"] == 240 * 1_000_000_000

    def test_signature_forbids_fast_mode_email_and_proxies(self) -> None:
        params = set(inspect.signature(GmapsScraperClient.build_job).parameters)
        assert "fast_mode" not in params
        assert "email" not in params
        assert "proxies" not in params
        assert "proxy" not in params

        with pytest.raises(TypeError):
            GmapsScraperClient.build_job(
                TERESINA,
                keywords=["padaria"],
                fast_mode=False,  # type: ignore[call-arg]
            )
        with pytest.raises(TypeError):
            GmapsScraperClient.build_job(
                TERESINA,
                keywords=["padaria"],
                proxies=["http://proxy:8080"],  # type: ignore[call-arg]
            )

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"keywords": []},
            {"keywords": [""]},
            {"keywords": ["padaria", "   "]},
            {"keywords": "padaria"},
            {"keywords": ["padaria"], "max_time_seconds": 179},
            {"keywords": ["padaria"], "max_time_seconds": 0},
            {"keywords": ["padaria"], "radius_m": 0},
            {"keywords": ["padaria"], "radius_m": -100},
            {"keywords": ["padaria"], "depth": 0},
            {"keywords": ["padaria"], "zoom": 0},
            {"keywords": ["padaria"], "zoom": 22},
            {"keywords": ["padaria"], "lang": "  "},
        ],
    )
    def test_rejects_invalid_arguments(self, kwargs: dict[str, Any]) -> None:
        with pytest.raises(ValueError):
            GmapsScraperClient.build_job(TERESINA, **kwargs)


class TestGmapsScraperClientLifecycle:
    """Full job lifecycle: POST -> poll -> download CSV -> DELETE in finally."""

    async def test_happy_path_polls_downloads_and_deletes(self) -> None:
        requests_seen: list[tuple[str, str]] = []
        poll_statuses = iter(["pending", "working", "ok"])
        submitted_body: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            requests_seen.append((request.method, request.url.path))
            if request.method == "POST" and request.url.path == "/api/v1/jobs":
                submitted_body.update(json.loads(request.content))
                return httpx.Response(201, json={"id": "job-123"})
            if request.method == "GET" and request.url.path == "/api/v1/jobs/job-123":
                return httpx.Response(
                    200, json={"id": "job-123", "status": next(poll_statuses)}
                )
            if (
                request.method == "GET"
                and request.url.path == "/api/v1/jobs/job-123/download"
            ):
                return httpx.Response(200, text=SAMPLE_CSV)
            if (
                request.method == "DELETE"
                and request.url.path == "/api/v1/jobs/job-123"
            ):
                return httpx.Response(204)
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(http, poll_seconds=0.001, wait_seconds=5.0)
        try:
            places = await client.scrape(TERESINA, keywords=["padaria"])
        finally:
            await http.aclose()

        assert submitted_body["fast_mode"] is True
        assert submitted_body["email"] is False
        assert submitted_body["max_time"] == MIN_GMAPS_MAX_TIME_SECONDS * 1_000_000_000
        assert requests_seen == [
            ("POST", "/api/v1/jobs"),
            ("GET", "/api/v1/jobs/job-123"),
            ("GET", "/api/v1/jobs/job-123"),
            ("GET", "/api/v1/jobs/job-123"),
            ("GET", "/api/v1/jobs/job-123/download"),
            ("DELETE", "/api/v1/jobs/job-123"),
        ]
        assert len(places) == 1
        place = places[0]
        assert place.source == GMAPS_SCRAPER_SOURCE
        assert place.external_id == "ChIJ-padaria-1"
        assert place.name == "Padaria Central"
        assert place.phone == "+55 86 99407-0266"
        assert place.state == "PI"
        assert place.city == "Teresina"
        assert place.neighborhood == "Fátima"
        assert place.postal_code == "64049-400"
        assert place.rating == 4.8

    async def test_failed_job_still_deletes_and_raises_job_error(self) -> None:
        deleted: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(201, json={"id": "job-fail"})
            if request.method == "GET":
                return httpx.Response(
                    200,
                    json={
                        "id": "job-fail",
                        "status": "failed",
                        "error": "upstream 429",
                    },
                )
            if request.method == "DELETE":
                deleted.append(request.url.path)
                return httpx.Response(200)
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(http, poll_seconds=0.001, wait_seconds=5.0)
        try:
            with pytest.raises(GmapsScraperJobError) as exc_info:
                await client.scrape(TERESINA, keywords=["padaria"])
        finally:
            await http.aclose()

        assert deleted == ["/api/v1/jobs/job-fail"]
        err = exc_info.value
        assert err.code == "GMAPS_SCRAPER_JOB_ERROR"
        assert err.status_code == 502
        assert err.job_id == "job-fail"
        assert err.status == "failed"
        assert err.reason == "upstream 429"

    async def test_timeout_still_deletes_and_raises_job_error(self) -> None:
        deleted: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(201, json={"id": "job-slow"})
            if request.method == "GET":
                return httpx.Response(200, json={"id": "job-slow", "status": "pending"})
            if request.method == "DELETE":
                deleted.append(request.url.path)
                return httpx.Response(200)
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(http, poll_seconds=0.005, wait_seconds=0.02)
        try:
            with pytest.raises(GmapsScraperJobError) as exc_info:
                await client.scrape(TERESINA, keywords=["padaria"])
        finally:
            await http.aclose()

        assert deleted == ["/api/v1/jobs/job-slow"]
        assert exc_info.value.job_id == "job-slow"
        assert exc_info.value.reason == "timeout"

    async def test_delete_failure_is_logged_without_masking_original_error(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                return httpx.Response(201, json={"id": "job-del-err"})
            if request.method == "GET":
                return httpx.Response(
                    200, json={"id": "job-del-err", "status": "failed"}
                )
            if request.method == "DELETE":
                return httpx.Response(500, text="boom")
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(http, poll_seconds=0.001, wait_seconds=5.0)
        with caplog.at_level(logging.WARNING):
            try:
                with pytest.raises(GmapsScraperJobError) as exc_info:
                    await client.scrape(TERESINA, keywords=["padaria"])
            finally:
                await http.aclose()

        assert exc_info.value.job_id == "job-del-err"
        assert exc_info.value.status == "failed"
        assert any("job-del-err" in rec.getMessage() for rec in caplog.records)

    @pytest.mark.parametrize(
        "bad_job_id",
        [
            "",
            ".",
            "..",
            "../admin",
            "a/b",
            "a\\b",
            "job?x=1",
            "job#frag",
            "job%2f1",
            "job with space",
            "job\n1",
        ],
    )
    async def test_rejects_path_traversal_job_ids(self, bad_job_id: str) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request.method)
            return httpx.Response(201, json={"id": bad_job_id})

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(http, poll_seconds=0.001, wait_seconds=1.0)
        try:
            with pytest.raises(ValueError, match="job_id"):
                await client.scrape(TERESINA, keywords=["padaria"])
        finally:
            await http.aclose()

        assert calls == ["POST"]

    async def test_search_nearby_implements_places_backend(self) -> None:
        seen_keywords: list[list[str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                body = json.loads(request.content)
                seen_keywords.append(body["keywords"])
                return httpx.Response(201, json={"id": "job-nearby"})
            if request.method == "GET" and request.url.path.endswith("/download"):
                return httpx.Response(200, text=SAMPLE_CSV)
            if request.method == "GET":
                return httpx.Response(200, json={"id": "job-nearby", "status": "ok"})
            return httpx.Response(204)

        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(handler),
        )
        client = GmapsScraperClient(
            http,
            default_keywords=["padaria"],
            poll_seconds=0.001,
            wait_seconds=5.0,
        )
        assert isinstance(client, PlacesBackend)
        try:
            first = await client.search_nearby(TERESINA, radius_m=500)
            second = await client.search_nearby(
                TERESINA, radius_m=500, included_types=["cafeteria"]
            )
        finally:
            await http.aclose()

        assert len(first) == 1
        assert len(second) == 1
        assert seen_keywords == [["padaria"], ["cafeteria"]]

    async def test_search_nearby_requires_keywords(self) -> None:
        http = gmaps_scraper_http_client(
            "http://gmaps-scraper:8080",
            transport=httpx.MockTransport(lambda _: httpx.Response(200)),
        )
        client = GmapsScraperClient(http)
        try:
            with pytest.raises(ValueError, match="keywords"):
                await client.search_nearby(TERESINA)
        finally:
            await http.aclose()


class TestParseGmapsCsv:
    """Pure CSV parser deduplication, normalization and error tolerance."""

    def test_deduplicates_skips_invalid_and_normalizes(self) -> None:
        csv_text = _make_csv(
            [
                {
                    "place_id": "id-1",
                    "title": "Loja Um",
                    "category": "Mercado",
                    "categories": "Mercado, Padaria",
                    "address": "Rua A, 10",
                    "complete_address": json.dumps(
                        {
                            "borough": "Centro",
                            "city": "São Paulo",
                            "state": "São Paulo",
                            "postal_code": "01000-000",
                        }
                    ),
                    "latitude": "-23.5505",
                    "longitude": "-46.6333",
                    "phone": "(11) 98765-4321",
                    "website": "https://loja1.example.com",
                    "review_rating": "0",
                },
                {
                    "place_id": "id-1",
                    "title": "Loja Um Duplicada",
                    "latitude": "-23.5505",
                    "longitude": "-46.6333",
                },
                {
                    "place_id": "",
                    "title": "Sem Place ID",
                    "latitude": "-23.5505",
                    "longitude": "-46.6333",
                },
                {
                    "place_id": "id-no-title",
                    "title": "   ",
                    "latitude": "-23.5505",
                    "longitude": "-46.6333",
                },
                {
                    "place_id": "id-bad-coord",
                    "title": "Coord Invalida",
                    "latitude": "nan",
                    "longitude": "-46.6333",
                },
                {
                    "place_id": "id-out-of-range",
                    "title": "Coord Fora",
                    "latitude": "95.0",
                    "longitude": "-46.6333",
                },
                {
                    "place_id": "id-malformed-json",
                    "title": "JSON Quebrado",
                    "complete_address": "{not-json",
                    "latitude": "-5.09",
                    "longitude": "-42.80",
                    "phone": "(11) 3000-0000",
                    "review_rating": "4.5",
                },
            ],
            bom=True,
        )

        places = parse_gmaps_csv(csv_text)

        assert [p.external_id for p in places] == ["id-1", "id-malformed-json"]
        first = places[0]
        assert first.source == "gmaps_scraper"
        assert first.name == "Loja Um"
        assert first.categories == ["Mercado", "Padaria"]
        assert first.phone == "+55 11 98765-4321"
        assert first.rating is None
        assert first.state == "SP"
        assert first.city == "São Paulo"
        assert first.neighborhood == "Centro"
        assert first.postal_code == "01000-000"

        second = places[1]
        assert second.phone == "+55 11 3000-0000"
        assert second.rating == 4.5
        assert second.city is None
        assert second.state is None

    @pytest.mark.parametrize(
        ("raw_phone", "expected"),
        [
            ("(86)99407-0266", "+55 86 99407-0266"),
            ("(11) 98765-4321", "+55 11 98765-4321"),
            ("+55 (11) 98765-4321", "+55 11 98765-4321"),
            ("5511987654321", "+55 11 98765-4321"),
            ("(11) 3000-0000", "+55 11 3000-0000"),
            ("+55 21 2222-3333", "+55 21 2222-3333"),
            ("0800 123 4567", "0800 123 4567"),
            ("+1 650-253-0000", "+1 650-253-0000"),
            ("", None),
        ],
    )
    def test_phone_normalization(self, raw_phone: str, expected: str | None) -> None:
        csv_text = _make_csv(
            [
                {
                    "place_id": "id-phone",
                    "title": "Teste",
                    "latitude": "-5.0892",
                    "longitude": "-42.8019",
                    "phone": raw_phone,
                }
            ]
        )
        (place,) = parse_gmaps_csv(csv_text)
        assert place.phone == expected

    def test_all_27_brazilian_states_normalize_to_uf(self) -> None:
        assert len(BR_STATE_NAME_TO_UF) == 27
        variants: list[tuple[str, str]] = [
            ("Acre", "AC"),
            ("Alagoas", "AL"),
            ("Amapá", "AP"),
            ("Amazonas", "AM"),
            ("Bahia", "BA"),
            ("Ceará", "CE"),
            ("Distrito Federal", "DF"),
            ("Espírito Santo", "ES"),
            ("Goiás", "GO"),
            ("Maranhão", "MA"),
            ("Mato Grosso", "MT"),
            ("Mato Grosso do Sul", "MS"),
            ("Minas Gerais", "MG"),
            ("Pará", "PA"),
            ("Paraíba", "PB"),
            ("Paraná", "PR"),
            ("Pernambuco", "PE"),
            ("Piauí", "PI"),
            ("State of Piauí", "PI"),
            ("Estado do Rio de Janeiro", "RJ"),
            ("Rio Grande do Norte", "RN"),
            ("Rio Grande do Sul", "RS"),
            ("Rondônia", "RO"),
            ("Roraima", "RR"),
            ("Santa Catarina", "SC"),
            ("Estado de São Paulo", "SP"),
            ("Sergipe", "SE"),
            ("Tocantins", "TO"),
            ("sp", "SP"),
            ("California", "California"),
        ]
        rows = [
            {
                "place_id": f"id-{idx}",
                "title": f"Place {idx}",
                "complete_address": json.dumps({"state": raw_state}),
                "latitude": "-5.0892",
                "longitude": "-42.8019",
            }
            for idx, (raw_state, _) in enumerate(variants)
        ]
        places = parse_gmaps_csv(_make_csv(rows))
        assert [place.state for place in places] == [
            expected for _, expected in variants
        ]


class TestFakeGmapsScraperClient:
    """``FakeGmapsScraperClient`` steering, spatial filtering and protocol parity."""

    async def test_fake_reexported_and_satisfies_places_backend(self) -> None:
        assert TopLevelFake is FakeGmapsScraperClient
        fake = FakeGmapsScraperClient(default_keywords=("padaria",))
        assert isinstance(fake, PlacesBackend)

        fake.add_csv(SAMPLE_CSV)
        fake.add_place(
            PlaceSchema(
                source=GMAPS_SCRAPER_SOURCE,
                external_id="ChIJ-far",
                name="Padaria Distante",
                coordinate=FAR_AWAY,
            )
        )

        near = await fake.search_nearby(TERESINA, radius_m=800)
        assert [p.external_id for p in near] == ["ChIJ-padaria-1"]
        assert fake.calls == ["search_nearby"]
        assert len(fake.jobs) == 1
        assert fake.jobs[0]["fast_mode"] is True
        assert fake.jobs[0]["email"] is False

    async def test_fake_supports_fail_next_and_build_job(self) -> None:
        fake = FakeGmapsScraperClient(default_keywords=("padaria",))
        payload = fake.build_job(TERESINA, keywords=["café"])
        assert payload["fast_mode"] is True
        assert payload["email"] is False

        fake.fail_next(GmapsScraperJobError(job_id="j1", status="failed"))
        with pytest.raises(GmapsScraperJobError) as exc_info:
            await fake.scrape(TERESINA, keywords=["padaria"])
        assert exc_info.value.job_id == "j1"


def test_gmaps_scraper_job_error_has_bilingual_i18n() -> None:
    catalog = default_message_catalog()
    pt = catalog.resolve("GMAPS_SCRAPER_JOB_ERROR", "pt-BR")
    en = catalog.resolve("GMAPS_SCRAPER_JOB_ERROR", "en-US")
    assert pt is not None and pt != ""
    assert en is not None and en != ""
    assert pt != en
