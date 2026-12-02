"""Offline tests for ``tempest_fastapi_sdk.geo.places`` and ``FakePlacesBackend``."""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import JsonValue

from tempest_fastapi_sdk.geo import (
    DEFAULT_OVERPASS_RETRY_STATUSES,
    BoundingBox,
    BoundingBoxPlacesBackend,
    Coordinate,
    OverpassPlacesBackend,
    PlacesBackend,
    PlaceSchema,
    parse_overpass_places,
)
from tempest_fastapi_sdk.testing.fakes import FakePlacesBackend
from tempest_fastapi_sdk.utils.http_client import HTTPClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy

_UA: str = "tempest-places-test/1.0 (https://example.com)"
_FAST_RETRY: RetryPolicy = RetryPolicy(
    max_attempts=3,
    backoff_initial_seconds=0.0,
    backoff_max_seconds=0.0,
    retry_statuses=DEFAULT_OVERPASS_RETRY_STATUSES,
)


def _decode_query(request: httpx.Request) -> str:
    """Extract the Overpass QL string from a form-encoded POST request.

    Args:
        request (httpx.Request): Captured outgoing request.

    Returns:
        str: Value of the ``data`` form field.
    """
    parsed: dict[str, list[str]] = parse_qs(request.content.decode("utf-8"))
    return parsed["data"][0]


def _mock_client(handler: object) -> httpx.AsyncClient:
    """Create an ``httpx.AsyncClient`` backed by ``httpx.MockTransport``.

    Args:
        handler (object): Request handler callable.

    Returns:
        httpx.AsyncClient: Client with no network access.
    """
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport)


class TestParseOverpassPlaces:
    """Pure parsing behavior of ``parse_overpass_places``."""

    def test_parses_node_with_full_address_and_contacts(self) -> None:
        """A node with ``addr:*``, ``phone``, ``website`` and ``shop`` maps cleanly."""
        payload: dict[str, JsonValue] = {
            "elements": [
                {
                    "type": "node",
                    "id": 1001,
                    "lat": -23.5614,
                    "lon": -46.6559,
                    "tags": {
                        "name": "Padaria Paulista",
                        "shop": "bakery",
                        "amenity": "cafe",
                        "addr:street": "Av. Paulista",
                        "addr:housenumber": "1000",
                        "addr:suburb": "Bela Vista",
                        "addr:city": "São Paulo",
                        "addr:state": "SP",
                        "addr:postcode": "01310-100",
                        "phone": "+55 11 3000-0000",
                        "website": "https://padaria.example.com",
                    },
                }
            ]
        }

        places: list[PlaceSchema] = parse_overpass_places(payload)

        assert len(places) == 1
        place: PlaceSchema = places[0]
        assert place.source == "overpass"
        assert place.external_id == "node/1001"
        assert place.name == "Padaria Paulista"
        assert place.coordinate == Coordinate(latitude=-23.5614, longitude=-46.6559)
        assert place.address == (
            "Av. Paulista, 1000, Bela Vista, São Paulo - SP, 01310-100"
        )
        assert place.categories == ["bakery", "cafe"]
        assert place.phone == "+55 11 3000-0000"
        assert place.website_uri == "https://padaria.example.com"
        assert place.rating is None
        assert place.neighborhood == "Bela Vista"
        assert place.city == "São Paulo"
        assert place.state == "SP"
        assert place.postal_code == "01310-100"
        assert place.raw_data["id"] == 1001

    def test_parses_way_with_out_center_and_contact_fallbacks(self) -> None:
        """Ways returned with ``out center;`` use ``center.lat`` / ``center.lon``."""
        payload: dict[str, JsonValue] = {
            "elements": [
                {
                    "type": "way",
                    "id": 2002,
                    "center": {"lat": -5.0892, "lon": -42.8019},
                    "tags": {
                        "name": "Mercado Central",
                        "amenity": "marketplace;cafe",
                        "addr:street": "Rua Rui Barbosa",
                        "addr:neighbourhood": "Centro",
                        "contact:phone": "+55 86 3221-0000",
                        "contact:website": "https://mercado.example.com",
                    },
                }
            ]
        }

        places: list[PlaceSchema] = parse_overpass_places(payload)

        assert len(places) == 1
        place: PlaceSchema = places[0]
        assert place.external_id == "way/2002"
        assert place.coordinate == Coordinate(latitude=-5.0892, longitude=-42.8019)
        assert place.address == "Rua Rui Barbosa, Centro"
        assert place.neighborhood == "Centro"
        assert place.phone == "+55 86 3221-0000"
        assert place.website_uri == "https://mercado.example.com"
        assert place.categories == ["marketplace", "cafe"]

    def test_discards_unnamed_and_malformed_elements(self) -> None:
        """Elements without a name or valid WGS84 coordinate are dropped."""
        payload: dict[str, JsonValue] = {
            "elements": [
                {"type": "node", "id": 1, "lat": -23.5, "lon": -46.6, "tags": {}},
                {
                    "type": "node",
                    "id": 2,
                    "lat": -23.5,
                    "lon": -46.6,
                    "tags": {"name": "   ", "shop": "books"},
                },
                {
                    "type": "way",
                    "id": 3,
                    "tags": {"name": "No Center"},
                },
                {
                    "type": "node",
                    "id": 4,
                    "lat": 95.0,
                    "lon": -46.6,
                    "tags": {"name": "Out of Bounds"},
                },
                {
                    "type": "node",
                    "id": 5,
                    "lat": True,
                    "lon": -46.6,
                    "tags": {"name": "Bool Coord"},
                },
                {
                    "type": "node",
                    "id": 6,
                    "lat": -23.55,
                    "lon": -46.63,
                    "tags": {"name": "Valid Place", "addr:full": "Praça da Sé"},
                },
            ]
        }

        places: list[PlaceSchema] = parse_overpass_places(payload)

        assert [place.external_id for place in places] == ["node/6"]
        assert places[0].address == "Praça da Sé"

    def test_empty_or_non_list_elements_returns_empty(self) -> None:
        """Missing or non-list ``elements`` yields an empty list."""
        assert parse_overpass_places({}) == []
        assert parse_overpass_places({"elements": "invalid"}) == []


class TestOverpassPlacesBackendValidation:
    """Constructor and input validation for ``OverpassPlacesBackend``."""

    @pytest.mark.parametrize(
        "bad_ua",
        [
            "",
            "   ",
            "python-httpx/0.28.1",
            "curl/8.5.0",
            "curl",
            "wget/1.21",
            "httpx",
            "Python-Requests/2.32.0",
        ],
    )
    def test_rejects_empty_or_generic_user_agent(self, bad_ua: str) -> None:
        """Generic HTTP client names fail fast instead of triggering HTTP 406."""
        with pytest.raises(ValueError, match="user_agent"):
            OverpassPlacesBackend(user_agent=bad_ua)

    @pytest.mark.parametrize(
        "bad_amenity",
        [
            "",
            "Cafe",
            "cafe|bar",
            'cafe"]; out; //',
            "fast food",
            "cafe-bar",
        ],
    )
    def test_rejects_invalid_amenity_types(self, bad_amenity: str) -> None:
        """Non-identifier amenity names are rejected to prevent QL injection."""
        with pytest.raises(ValueError, match="amenity"):
            OverpassPlacesBackend(
                user_agent=_UA,
                amenity_types=[bad_amenity],
            )

    def test_rejects_blank_base_url_and_zero_attempts(self) -> None:
        """Blank base URLs and zero-attempt retry policies raise ``ValueError``."""
        with pytest.raises(ValueError, match="base_url"):
            OverpassPlacesBackend(user_agent=_UA, base_url="   ")
        with pytest.raises(ValueError, match="max_attempts"):
            OverpassPlacesBackend(
                user_agent=_UA,
                retry_policy=RetryPolicy(max_attempts=0),
            )

    def test_satisfies_places_protocols(self) -> None:
        """``OverpassPlacesBackend`` satisfies both runtime-checkable protocols."""
        backend = OverpassPlacesBackend(
            user_agent=_UA,
            client=_mock_client(lambda r: httpx.Response(200, json={"elements": []})),
        )
        assert isinstance(backend, PlacesBackend)
        assert isinstance(backend, BoundingBoxPlacesBackend)


class TestOverpassPlacesBackendQueries:
    """Overpass QL generation, transport headers, retries and tag lookups."""

    async def test_search_nearby_builds_around_query_and_sends_user_agent(self) -> None:
        """``search_nearby`` sends an ``around:`` query with ``out center;``."""
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["method"] = request.method
            captured["ua"] = request.headers.get("user-agent", "")
            captured["accept"] = request.headers.get("accept", "")
            captured["query"] = _decode_query(request)
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {
                            "type": "node",
                            "id": 42,
                            "lat": -23.5505,
                            "lon": -46.6333,
                            "tags": {"name": "Café Sé", "amenity": "cafe"},
                        }
                    ]
                },
            )

        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                amenity_types=("cafe", "restaurant"),
                retry_policy=_FAST_RETRY,
            )
            places: list[PlaceSchema] = await backend.search_nearby(
                Coordinate(latitude=-23.5505, longitude=-46.6333),
                radius_m=600,
                timeout_s=30,
            )

        assert captured["method"] == "POST"
        assert captured["ua"] == _UA
        assert captured["accept"] == "application/json"
        query: str = captured["query"]
        assert "[out:json][timeout:30];" in query
        assert 'node["name"]["shop"](around:600,-23.5505,-46.6333);' in query
        assert (
            'node["name"]["amenity"~"^(cafe|restaurant)$"](around:600,-23.5505,-46.6333);'
            in query
        )
        assert 'way["name"]["shop"](around:600,-23.5505,-46.6333);' in query
        assert (
            'way["name"]["amenity"~"^(cafe|restaurant)$"](around:600,-23.5505,-46.6333);'
            in query
        )
        assert query.endswith("out center;")
        assert len(places) == 1
        assert places[0].external_id == "node/42"

    async def test_search_nearby_with_empty_amenities_queries_shops_only(self) -> None:
        """Passing ``amenity_types=()`` emits only the ``shop`` clauses."""
        seen_query: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_query.append(_decode_query(request))
            return httpx.Response(200, json={"elements": []})

        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                amenity_types=(),
                retry_policy=_FAST_RETRY,
            )
            places: list[PlaceSchema] = await backend.search_nearby(
                Coordinate(latitude=-23.55, longitude=-46.63),
            )

        assert places == []
        assert '["shop"]' in seen_query[0]
        assert '["amenity"' not in seen_query[0]

    async def test_search_bbox_uses_south_west_north_east_order(self) -> None:
        """``search_bbox`` serializes ``(min_lat,min_lon,max_lat,max_lon)``."""
        seen_query: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_query.append(_decode_query(request))
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {
                            "type": "way",
                            "id": 99,
                            "center": {"lat": -23.55, "lon": -46.65},
                            "tags": {"name": "Livraria", "shop": "books"},
                        }
                    ]
                },
            )

        bbox = BoundingBox(
            min_latitude=-23.6,
            max_latitude=-23.5,
            min_longitude=-46.7,
            max_longitude=-46.6,
        )
        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                amenity_types=("cafe",),
                retry_policy=_FAST_RETRY,
            )
            places: list[PlaceSchema] = await backend.search_bbox(bbox, timeout_s=120)

        assert "[out:json][timeout:120];" in seen_query[0]
        assert 'node["name"]["shop"](-23.6,-46.7,-23.5,-46.6);' in seen_query[0]
        assert 'way["name"]["shop"](-23.6,-46.7,-23.5,-46.6);' in seen_query[0]
        assert len(places) == 1
        assert places[0].external_id == "way/99"

    async def test_search_validates_radius_timeout_and_bbox(self) -> None:
        """Invalid radius, timeout or inverted bounding box raises ``ValueError``."""
        async with _mock_client(
            lambda r: httpx.Response(200, json={"elements": []})
        ) as client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=client)
            point = Coordinate(latitude=-23.55, longitude=-46.63)

            with pytest.raises(ValueError, match="radius_m"):
                await backend.search_nearby(point, radius_m=0)
            with pytest.raises(ValueError, match="timeout_s"):
                await backend.search_nearby(point, timeout_s=0)
            with pytest.raises(ValueError, match="timeout_s"):
                await backend.search_bbox(
                    BoundingBox(
                        min_latitude=-23.6,
                        max_latitude=-23.5,
                        min_longitude=-46.7,
                        max_longitude=-46.6,
                    ),
                    timeout_s=-1,
                )
            with pytest.raises(ValueError, match="bbox"):
                await backend.search_bbox(
                    BoundingBox(
                        min_latitude=-23.4,
                        max_latitude=-23.5,
                        min_longitude=-46.7,
                        max_longitude=-46.6,
                    )
                )

    @pytest.mark.parametrize(
        ("osm_id", "expected_line"),
        [
            ("node/123", "node(123);"),
            ("way/456", "way(456);"),
            ("relation/789", "relation(789);"),
        ],
    )
    async def test_fetch_tags_happy_path(
        self,
        osm_id: str,
        expected_line: str,
    ) -> None:
        """``fetch_tags`` returns stringified tags for valid OSM element IDs."""
        seen_query: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_query.append(_decode_query(request))
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {
                            "type": osm_id.split("/", 1)[0],
                            "id": int(osm_id.split("/", 1)[1]),
                            "tags": {
                                "name": "Farmácia Boa Saúde",
                                "opening_hours": "Mo-Sa 08:00-20:00",
                            },
                        }
                    ]
                },
            )

        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=client)
            tags: dict[str, str] = await backend.fetch_tags(osm_id, timeout_s=20)

        assert "[out:json][timeout:20];" in seen_query[0]
        assert expected_line in seen_query[0]
        assert seen_query[0].endswith("out tags;")
        assert tags == {
            "name": "Farmácia Boa Saúde",
            "opening_hours": "Mo-Sa 08:00-20:00",
        }

    async def test_fetch_tags_returns_empty_dict_when_missing(self) -> None:
        """Absent elements yield an empty tag dictionary."""
        async with _mock_client(
            lambda r: httpx.Response(200, json={"elements": []})
        ) as client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=client)
            assert await backend.fetch_tags("node/999999") == {}

    @pytest.mark.parametrize(
        "malicious_id",
        [
            "",
            "node/123); out; //",
            "way/123\nout meta;",
            "area/123",
            "node/abc",
            "node/0",
            "node/-5",
            "node/123/extra",
            "123",
            "node/١٢٣",
        ],
    )
    async def test_fetch_tags_rejects_injection_and_malformed_ids(
        self,
        malicious_id: str,
    ) -> None:
        """Malformed or injected ``osm_id`` values are rejected before HTTP I/O."""
        called: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called.append(1)
            return httpx.Response(200, json={"elements": []})

        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=client)
            with pytest.raises(ValueError, match="osm_id"):
                await backend.fetch_tags(malicious_id)

        assert called == []

    @pytest.mark.parametrize("status_code", [429, 502, 503, 504])
    async def test_retries_transient_overpass_statuses(self, status_code: int) -> None:
        """Transient ``429`` and ``502``-``504`` statuses retry and recover."""
        attempts: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(1)
            if len(attempts) < 3:
                return httpx.Response(status_code, text="busy")
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {
                            "type": "node",
                            "id": 7,
                            "lat": -23.55,
                            "lon": -46.63,
                            "tags": {"name": "Recuperado", "shop": "coffee"},
                        }
                    ]
                },
            )

        async with _mock_client(handler) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                retry_policy=_FAST_RETRY,
            )
            places: list[PlaceSchema] = await backend.search_nearby(
                Coordinate(latitude=-23.55, longitude=-46.63)
            )

        assert len(attempts) == 3
        assert len(places) == 1
        assert places[0].name == "Recuperado"

    async def test_does_not_retry_client_error_406_and_raises_after_exhaustion(
        self,
    ) -> None:
        """Non-retryable statuses fail immediately; exhausted retries raise."""
        attempts_406: list[int] = []

        def handler_406(request: httpx.Request) -> httpx.Response:
            attempts_406.append(1)
            return httpx.Response(406, text="Not Acceptable")

        async with _mock_client(handler_406) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                retry_policy=_FAST_RETRY,
            )
            with pytest.raises(httpx.HTTPStatusError) as exc_info:
                await backend.search_nearby(
                    Coordinate(latitude=-23.55, longitude=-46.63)
                )
        assert exc_info.value.response.status_code == 406
        assert len(attempts_406) == 1

        attempts_503: list[int] = []

        def handler_503(request: httpx.Request) -> httpx.Response:
            attempts_503.append(1)
            return httpx.Response(503, text="Overloaded")

        async with _mock_client(handler_503) as client:
            backend = OverpassPlacesBackend(
                user_agent=_UA,
                client=client,
                retry_policy=_FAST_RETRY,
            )
            with pytest.raises(httpx.HTTPStatusError) as exc_info_503:
                await backend.search_nearby(
                    Coordinate(latitude=-23.55, longitude=-46.63)
                )
        assert exc_info_503.value.response.status_code == 503
        assert len(attempts_503) == 3

    async def test_works_with_sdk_http_client(self) -> None:
        """Passing an SDK ``HTTPClient`` delegates transport and retries to it."""
        attempts: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(1)
            if len(attempts) == 1:
                return httpx.Response(429, text="rate limited")
            return httpx.Response(
                200,
                json={
                    "elements": [
                        {
                            "type": "node",
                            "id": 55,
                            "lat": -23.55,
                            "lon": -46.63,
                            "tags": {"name": "Via HTTPClient", "amenity": "cafe"},
                        }
                    ]
                },
            )

        transport = httpx.MockTransport(handler)
        async with HTTPClient(
            transport=transport,
            retry_policy=_FAST_RETRY,
            failure_threshold=0,
        ) as http_client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=http_client)
            places: list[PlaceSchema] = await backend.search_nearby(
                Coordinate(latitude=-23.55, longitude=-46.63)
            )
            await backend.aclose()
            assert not http_client._client.is_closed

        assert len(attempts) == 2
        assert [p.name for p in places] == ["Via HTTPClient"]

    async def test_context_manager_closes_owned_client_only(self) -> None:
        """Owned clients close on ``__aexit__``; injected clients stay open."""
        async with OverpassPlacesBackend(user_agent=_UA) as owned_backend:
            assert isinstance(owned_backend._client, httpx.AsyncClient)
            assert not owned_backend._client.is_closed
        assert owned_backend._client.is_closed

        injected = _mock_client(lambda r: httpx.Response(200, json={"elements": []}))
        async with OverpassPlacesBackend(user_agent=_UA, client=injected):
            pass
        assert not injected.is_closed
        await injected.aclose()

    async def test_rejects_non_object_json_response(self) -> None:
        """A non-dict JSON body raises ``ValueError``."""
        async with _mock_client(
            lambda r: httpx.Response(200, json=["unexpected"])
        ) as client:
            backend = OverpassPlacesBackend(user_agent=_UA, client=client)
            with pytest.raises(ValueError, match="JSON object"):
                await backend.search_nearby(
                    Coordinate(latitude=-23.55, longitude=-46.63)
                )


class TestFakePlacesBackend:
    """Behavior of ``FakePlacesBackend`` for offline service tests."""

    async def test_filters_nearby_and_bbox_and_records_queries(self) -> None:
        """``FakePlacesBackend`` filters spatially and records all queries."""
        near = PlaceSchema(
            source="overpass",
            external_id="node/1",
            name="Padaria Próxima",
            coordinate=Coordinate(latitude=-23.5505, longitude=-46.6333),
            categories=["bakery"],
        )
        far = PlaceSchema(
            source="overpass",
            external_id="node/2",
            name="Padaria Distante",
            coordinate=Coordinate(latitude=-22.9068, longitude=-43.1729),
            categories=["bakery"],
        )

        fake = FakePlacesBackend([near])
        fake.add_place(far)
        fake.add_tags("node/1", {"name": "Padaria Próxima", "opening_hours": "24/7"})

        assert isinstance(fake, PlacesBackend)
        assert isinstance(fake, BoundingBoxPlacesBackend)

        center = Coordinate(latitude=-23.5506, longitude=-46.6334)
        nearby: list[PlaceSchema] = await fake.search_nearby(center, radius_m=500)
        assert [p.external_id for p in nearby] == ["node/1"]
        assert fake.nearby_queries == [(center, 500)]

        bbox = BoundingBox(
            min_latitude=-23.6,
            max_latitude=-23.5,
            min_longitude=-46.7,
            max_longitude=-46.6,
        )
        in_box: list[PlaceSchema] = await fake.search_bbox(bbox)
        assert [p.external_id for p in in_box] == ["node/1"]
        assert fake.bbox_queries == [bbox]

        tags: dict[str, str] = await fake.fetch_tags("node/1")
        assert tags == {"name": "Padaria Próxima", "opening_hours": "24/7"}
        tags["mutated"] = "yes"
        assert "mutated" not in await fake.fetch_tags("node/1")
        assert await fake.fetch_tags("node/999") == {}
        assert fake.tag_queries == ["node/1", "node/1", "node/999"]
        assert fake.calls == [
            "search_nearby",
            "search_bbox",
            "fetch_tags",
            "fetch_tags",
            "fetch_tags",
        ]

    async def test_fail_next_steers_failure_path(self) -> None:
        """``fail_next`` raises the queued exception once and recovers."""
        fake = FakePlacesBackend()
        fake.fail_next(RuntimeError("overpass unavailable"))

        with pytest.raises(RuntimeError, match="overpass unavailable"):
            await fake.search_nearby(Coordinate(latitude=-23.55, longitude=-46.63))

        assert (
            await fake.search_nearby(Coordinate(latitude=-23.55, longitude=-46.63))
            == []
        )
