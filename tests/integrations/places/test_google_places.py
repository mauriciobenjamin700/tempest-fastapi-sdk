"""Offline unit tests for ``tempest_fastapi_sdk.integrations.places.google_places``."""

from __future__ import annotations

import json
import math

import httpx
import pytest
from pydantic import JsonValue

from tempest_fastapi_sdk.exceptions import (
    GooglePlacesException,
    default_message_catalog,
)
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema
from tempest_fastapi_sdk.integrations.places.google_places import (
    DEFAULT_DETAILS_FIELD_MASK,
    DEFAULT_GOOGLE_PLACES_BASE_URL,
    DEFAULT_NEARBY_FIELD_MASK,
    GOOGLE_PLACES_API_KEY_HEADER,
    GOOGLE_PLACES_FIELD_MASK_HEADER,
    GOOGLE_PLACES_SOURCE,
    MAX_NEARBY_RESULTS,
    WEBSITE_FIELD_MASK,
    GooglePlacesClient,
    google_places_http_client,
    parse_google_place,
    parse_google_places,
)
from tempest_fastapi_sdk.testing.fakes import FakePlacesBackend
from tempest_fastapi_sdk.utils.retry import RetryPolicy

ORIGIN: Coordinate = Coordinate(latitude=-23.5505, longitude=-46.6333)
SAMPLE_PLACE_ID: str = "ChIJN1t_tDeuEmsRUsoyG83frY4"


class TestGooglePlacesHTTPClientFactory:
    """Validation and header behavior of :func:`google_places_http_client`."""

    @pytest.mark.asyncio
    async def test_sets_api_key_accept_and_extra_headers(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "  AIzaKey123  ",
            base_url="https://places.example.com/",
            timeout=12.0,
            extra_headers={"X-Custom-Trace": "trace-42"},
            transport=httpx.MockTransport(handler),
        ) as http:
            assert http.base_url == "https://places.example.com"
            assert http.timeout == 12.0
            await http.get("/v1/places/abc")

        assert len(captured) == 1
        req: httpx.Request = captured[0]
        assert req.headers[GOOGLE_PLACES_API_KEY_HEADER] == "AIzaKey123"
        assert req.headers["Accept"] == "application/json"
        assert req.headers["X-Custom-Trace"] == "trace-42"

    @pytest.mark.parametrize("bad_key", ["", "   ", "\t\n"])
    def test_rejects_empty_api_key(self, bad_key: str) -> None:
        with pytest.raises(ValueError, match="api_key"):
            google_places_http_client(bad_key)

    @pytest.mark.parametrize("bad_url", ["", "   ", "/"])
    def test_rejects_empty_base_url(self, bad_url: str) -> None:
        with pytest.raises(ValueError, match="base_url"):
            google_places_http_client("AIzaKey123", base_url=bad_url)

    @pytest.mark.parametrize("bad_timeout", [0.0, -5.0, math.nan, math.inf, True])
    def test_rejects_invalid_timeout(self, bad_timeout: float) -> None:
        with pytest.raises(ValueError, match="timeout"):
            google_places_http_client("AIzaKey123", timeout=bad_timeout)

    def test_default_base_url_is_official_places_v1_origin(self) -> None:
        assert DEFAULT_GOOGLE_PLACES_BASE_URL == "https://places.googleapis.com"


class TestParseGooglePlaces:
    """Offline parsing of Google Places API (New) v1 payloads."""

    def test_parses_full_search_nearby_payload(self) -> None:
        payload: dict[str, JsonValue] = {
            "places": [
                {
                    "id": SAMPLE_PLACE_ID,
                    "displayName": {"text": "Padaria Central", "languageCode": "pt"},
                    "formattedAddress": (
                        "Av. Paulista, 1000 - Bela Vista, São Paulo - SP"
                    ),
                    "location": {"latitude": -23.5614, "longitude": -46.6559},
                    "types": ["bakery", "cafe", "bakery", "  "],
                    "rating": 4.7,
                    "internationalPhoneNumber": "+55 11 3000-0000",
                    "websiteUri": "https://padaria.example.com",
                }
            ]
        }
        places: list[PlaceSchema] = parse_google_places(payload)
        assert len(places) == 1
        place: PlaceSchema = places[0]
        assert place.source == GOOGLE_PLACES_SOURCE
        assert place.external_id == SAMPLE_PLACE_ID
        assert place.name == "Padaria Central"
        assert place.coordinate == Coordinate(latitude=-23.5614, longitude=-46.6559)
        assert place.address == "Av. Paulista, 1000 - Bela Vista, São Paulo - SP"
        assert place.categories == ["bakery", "cafe"]
        assert place.rating == 4.7
        assert place.phone == "+55 11 3000-0000"
        assert place.website_uri == "https://padaria.example.com"
        assert place.raw_data["id"] == SAMPLE_PLACE_ID

    def test_falls_back_to_resource_name_and_national_phone(self) -> None:
        item: dict[str, JsonValue] = {
            "name": f"places/{SAMPLE_PLACE_ID}",
            "displayName": "Café da Esquina",
            "nationalPhoneNumber": "(11) 3000-0000",
        }
        parsed: PlaceSchema | None = parse_google_place(item)
        assert parsed is not None
        assert parsed.external_id == SAMPLE_PLACE_ID
        assert parsed.name == "Café da Esquina"
        assert parsed.coordinate is None
        assert parsed.phone == "(11) 3000-0000"

    def test_discards_missing_id_missing_name_and_invalid_coords_or_rating(
        self,
    ) -> None:
        payload: dict[str, JsonValue] = {
            "places": [
                {"displayName": {"text": "Sem ID"}},
                {"id": "ChIJNoName", "displayName": {"text": "   "}},
                "not-a-dict",
                {
                    "id": "ChIJValidBadLoc",
                    "displayName": {"text": "Local Com Loc Inválida"},
                    "location": {"latitude": 99.0, "longitude": 0.0},
                    "rating": True,
                },
            ]
        }
        places: list[PlaceSchema] = parse_google_places(payload)
        assert len(places) == 1
        assert places[0].external_id == "ChIJValidBadLoc"
        assert places[0].coordinate is None
        assert places[0].rating is None

    def test_empty_or_missing_places_key_returns_empty_list(self) -> None:
        assert parse_google_places({}) == []
        assert parse_google_places({"places": []}) == []
        assert parse_google_places({"places": "invalid"}) == []


class TestGooglePlacesClientSearchNearby:
    """``POST /v1/places:searchNearby`` requests, payload and normalization."""

    @pytest.mark.asyncio
    async def test_satisfies_places_backend_protocol(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            assert isinstance(client, PlacesBackend)

    @pytest.mark.asyncio
    async def test_sends_expected_headers_body_and_normalizes_response(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(
                200,
                json={
                    "places": [
                        {
                            "id": SAMPLE_PLACE_ID,
                            "displayName": {"text": "Farmácia Central"},
                            "formattedAddress": "Rua Direita, 50, São Paulo - SP",
                            "location": {"latitude": -23.5501, "longitude": -46.6340},
                            "types": ["pharmacy", "health"],
                            "rating": 4.5,
                            "internationalPhoneNumber": "+55 11 3100-0000",
                            "websiteUri": "https://farmacia.example.com",
                        }
                    ]
                },
            )

        async with google_places_http_client(
            "AIzaSecretKey",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            places: list[PlaceSchema] = await client.search_nearby(
                ORIGIN,
                radius_m=1200,
                included_types=("pharmacy", "drugstore", "pharmacy"),
                max_results=10,
            )

        assert len(captured) == 1
        req: httpx.Request = captured[0]
        assert req.method == "POST"
        assert req.url.path == "/v1/places:searchNearby"
        assert req.headers[GOOGLE_PLACES_API_KEY_HEADER] == "AIzaSecretKey"
        assert req.headers[GOOGLE_PLACES_FIELD_MASK_HEADER] == ",".join(
            DEFAULT_NEARBY_FIELD_MASK
        )

        body: dict[str, JsonValue] = json.loads(req.content.decode("utf-8"))
        assert body == {
            "locationRestriction": {
                "circle": {
                    "center": {
                        "latitude": ORIGIN.latitude,
                        "longitude": ORIGIN.longitude,
                    },
                    "radius": 1200.0,
                }
            },
            "maxResultCount": 10,
            "includedTypes": ["pharmacy", "drugstore"],
        }

        assert len(places) == 1
        assert places[0].source == "google_places"
        assert places[0].external_id == SAMPLE_PLACE_ID
        assert places[0].categories == ["pharmacy", "health"]
        assert places[0].rating == 4.5
        assert places[0].phone == "+55 11 3100-0000"
        assert places[0].website_uri == "https://farmacia.example.com"

    @pytest.mark.asyncio
    async def test_omits_included_types_when_empty_and_accepts_custom_field_mask(
        self,
    ) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            places: list[PlaceSchema] = await client.search_nearby(
                ORIGIN,
                field_mask=("places.id", "places.displayName"),
            )

        assert places == []
        req: httpx.Request = captured[0]
        assert req.headers[GOOGLE_PLACES_FIELD_MASK_HEADER] == (
            "places.id,places.displayName"
        )
        body: dict[str, JsonValue] = json.loads(req.content.decode("utf-8"))
        assert "includedTypes" not in body
        assert body["maxResultCount"] == MAX_NEARBY_RESULTS

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_radius", [0, -100, True])
    async def test_rejects_invalid_radius(self, bad_radius: int) -> None:
        calls: int = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(ValueError, match="radius_m"):
                await client.search_nearby(ORIGIN, radius_m=bad_radius)

        assert calls == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_max", [0, -1, 21, 100, True])
    async def test_rejects_invalid_max_results(self, bad_max: int) -> None:
        calls: int = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(ValueError, match="max_results"):
                await client.search_nearby(ORIGIN, max_results=bad_max)

        assert calls == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_mask",
        [(), ("",), ("places.id", "  "), ("places.id,places.name",), "places.id"],
    )
    async def test_rejects_invalid_field_mask(self, bad_mask: object) -> None:
        calls: int = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(ValueError, match="field_mask"):
                await client.search_nearby(ORIGIN, field_mask=bad_mask)  # type: ignore[arg-type]

        assert calls == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_types", ["restaurant", ("",), ("cafe", "  ")])
    async def test_rejects_invalid_included_types(self, bad_types: object) -> None:
        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={})),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(ValueError, match="included_types"):
                await client.search_nearby(ORIGIN, included_types=bad_types)  # type: ignore[arg-type]


class TestGooglePlacesClientDetailsAndWebsite:
    """``GET /v1/places/{place_id}`` details, website lookup and path safety."""

    @pytest.mark.asyncio
    async def test_get_place_details_200_with_default_lean_field_mask(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(
                200,
                json={
                    "id": SAMPLE_PLACE_ID,
                    "displayName": {"text": "Café Paulista"},
                    "websiteUri": "https://cafepaulista.example.com",
                },
            )

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            place: PlaceSchema | None = await client.get_place_details(SAMPLE_PLACE_ID)

        assert place is not None
        assert place.source == "google_places"
        assert place.external_id == SAMPLE_PLACE_ID
        assert place.name == "Café Paulista"
        assert place.website_uri == "https://cafepaulista.example.com"
        assert place.coordinate is None

        assert len(captured) == 1
        assert captured[0].method == "GET"
        assert captured[0].url.path == f"/v1/places/{SAMPLE_PLACE_ID}"
        assert captured[0].headers[GOOGLE_PLACES_FIELD_MASK_HEADER] == ",".join(
            DEFAULT_DETAILS_FIELD_MASK
        )

    @pytest.mark.asyncio
    async def test_get_place_details_returns_none_on_404(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                404,
                json={"error": {"code": 404, "status": "NOT_FOUND"}},
            )

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            assert await client.get_place_details("ChIJMissing") is None

    @pytest.mark.asyncio
    async def test_get_place_details_percent_encodes_reserved_characters(self) -> None:
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return httpx.Response(
                200,
                json={"id": "ChIJ?foo#bar", "displayName": {"text": "Encoded"}},
            )

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            place: PlaceSchema | None = await client.get_place_details("ChIJ?foo#bar")

        assert place is not None
        assert captured[0].url.raw_path == b"/v1/places/ChIJ%3Ffoo%23bar"

    @pytest.mark.asyncio
    async def test_get_place_website_uses_minimal_mask_and_handles_missing_and_404(
        self,
    ) -> None:
        captured: list[httpx.Request] = []
        responses: list[httpx.Response] = [
            httpx.Response(200, json={"websiteUri": "  https://site.example.com  "}),
            httpx.Response(200, json={}),
            httpx.Response(404, json={"error": {"status": "NOT_FOUND"}}),
        ]

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return responses.pop(0)

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            assert (
                await client.get_place_website(SAMPLE_PLACE_ID)
                == "https://site.example.com"
            )
            assert await client.get_place_website(SAMPLE_PLACE_ID) is None
            assert await client.get_place_website(SAMPLE_PLACE_ID) is None

        assert all(
            req.headers[GOOGLE_PLACES_FIELD_MASK_HEADER] == ",".join(WEBSITE_FIELD_MASK)
            for req in captured
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_place_id",
        [
            "",
            "   ",
            ".",
            "..",
            "../other",
            "ChIJ/../admin",
            "places/ChIJ123",
            "a/b",
            "a\\b",
            "ChIJ\nHeader: x",
        ],
    )
    async def test_rejects_invalid_or_traversal_place_id_without_network(
        self,
        bad_place_id: str,
    ) -> None:
        calls: int = 0

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={})

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(ValueError, match="place_id"):
                await client.get_place_details(bad_place_id)
            with pytest.raises(ValueError, match="place_id"):
                await client.get_place_website(bad_place_id)

        assert calls == 0


class TestGooglePlacesClientErrors:
    """Typed :class:`GooglePlacesException` handling and i18n coverage."""

    @pytest.mark.asyncio
    async def test_http_error_raises_typed_exception_with_status_and_reason(
        self,
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                403,
                json={
                    "error": {
                        "code": 403,
                        "message": "The caller does not have permission",
                        "status": "PERMISSION_DENIED",
                    }
                },
            )

        async with google_places_http_client(
            "AIzaSecretDoNotLeak",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(GooglePlacesException) as exc_info:
                await client.search_nearby(ORIGIN)

        err: GooglePlacesException = exc_info.value
        assert err.status_code == 502
        assert err.code == "GOOGLE_PLACES_ERROR"
        assert err.upstream_status == 403
        assert err.reason == "PERMISSION_DENIED"
        assert err.details == {"status": 403, "reason": "PERMISSION_DENIED"}
        assert "AIzaSecretDoNotLeak" not in err.message

        catalog = default_message_catalog()
        assert (
            catalog.resolve(err.code, "pt-BR") == "O Google Places recusou a requisição"
        )
        assert catalog.resolve(err.code, "en-US") == "Google Places refused the request"

    @pytest.mark.asyncio
    async def test_500_on_details_and_website_raises_google_places_exception(
        self,
    ) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="internal failure")

        async with google_places_http_client(
            "AIzaKey123",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(GooglePlacesException) as details_exc:
                await client.get_place_details(SAMPLE_PLACE_ID)
            with pytest.raises(GooglePlacesException) as web_exc:
                await client.get_place_website(SAMPLE_PLACE_ID)

        assert details_exc.value.upstream_status == 500
        assert web_exc.value.upstream_status == 500

    @pytest.mark.asyncio
    async def test_transport_error_raises_google_places_exception(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        async with google_places_http_client(
            "AIzaKey123",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(GooglePlacesException) as exc_info:
                await client.search_nearby(ORIGIN)

        assert exc_info.value.upstream_status is None
        assert exc_info.value.reason == "transport_error"

    @pytest.mark.asyncio
    async def test_malformed_json_raises_google_places_exception(self) -> None:
        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=["unexpected", "list"])

        async with google_places_http_client(
            "AIzaKey123",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            with pytest.raises(GooglePlacesException) as exc_info:
                await client.search_nearby(ORIGIN)

        assert exc_info.value.upstream_status == 200
        assert exc_info.value.reason == "malformed_response"


class TestPlacesBackendInterchangeability:
    """Domain services on ``PlacesBackend`` swap Google Places and fakes."""

    @pytest.mark.asyncio
    async def test_service_accepts_both_google_places_client_and_fake(self) -> None:
        async def find_place_names(
            backend: PlacesBackend,
            center: Coordinate,
        ) -> list[str]:
            places: list[PlaceSchema] = await backend.search_nearby(
                center, radius_m=500
            )
            return [place.name for place in places]

        fake = FakePlacesBackend(
            [
                PlaceSchema(
                    source="google_places",
                    external_id=SAMPLE_PLACE_ID,
                    name="Padaria Fake",
                    coordinate=ORIGIN,
                ),
                PlaceSchema(
                    source="google_places",
                    external_id="ChIJNoCoord",
                    name="Sem Coordenada",
                ),
            ]
        )
        assert await find_place_names(fake, ORIGIN) == ["Padaria Fake"]

        def handler(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "places": [
                        {
                            "id": SAMPLE_PLACE_ID,
                            "displayName": {"text": "Padaria Google"},
                            "location": {
                                "latitude": ORIGIN.latitude,
                                "longitude": ORIGIN.longitude,
                            },
                        }
                    ]
                },
            )

        async with google_places_http_client(
            "AIzaKey123",
            transport=httpx.MockTransport(handler),
        ) as http:
            client = GooglePlacesClient(http)
            assert await find_place_names(client, ORIGIN) == ["Padaria Google"]
