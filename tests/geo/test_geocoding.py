"""Tests for the Nominatim geocoding backend (mocked httpx transport).

Every payload used here is a response recorded from the public
``nominatim.openstreetmap.org`` instance — ``format=jsonv2&addressdetails=1``,
``Accept-Language: pt-BR``, 2026-10-07 — and stored under
``tests/geo/fixtures``: a museum in Teresina/PI, the Sé station in
São Paulo/SP, the town of Coivaras/PI and the village of São José da
Tenda/PI. Derived cases (a key removed) say so in their own docstring.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx
import pytest

from tempest_fastapi_sdk.geo import (
    BoundingBox,
    CachedGeocodingBackend,
    Coordinate,
    GeocodeAddress,
    GeocodingBackend,
    InMemoryGeocodeCacheStore,
    NominatimBackend,
)
from tempest_fastapi_sdk.testing.fakes import FakeGeocodingBackend

_FIXTURES: Path = Path(__file__).resolve().parent / "fixtures"


def _payload(name: str) -> dict[str, Any]:
    """Load one recorded Nominatim payload from disk.

    Args:
        name: File name inside ``tests/geo/fixtures``.

    Returns:
        The payload exactly as the server returned it.
    """
    payload: dict[str, Any] = json.loads((_FIXTURES / name).read_text(encoding="utf-8"))
    return payload


def _client(handler: object) -> httpx.AsyncClient:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport)


class TestNominatimBackend:
    def test_is_geocoding_backend(self) -> None:
        backend = NominatimBackend(
            http_client=_client(lambda r: httpx.Response(200, json=[])),
        )
        assert isinstance(backend, GeocodingBackend)

    async def test_geocode_parses_first_result(self) -> None:
        """The search entry is the recorded Teresina payload, wrapped in a list."""
        results = [_payload("nominatim_reverse_teresina.json")]
        async with _client(lambda r: httpx.Response(200, json=results)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.geocode("Teresina")
        assert result is not None
        assert result.coordinate.latitude == -5.0892285
        assert result.place_type == "museum"

    async def test_geocode_empty_returns_none(self) -> None:
        async with _client(lambda r: httpx.Response(200, json=[])) as client:
            backend = NominatimBackend(http_client=client)
            assert await backend.geocode("nowhere") is None

    async def test_reverse_parses_result(self) -> None:
        payload = _payload("nominatim_reverse_sao_paulo.json")
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-23.5505, longitude=-46.6333),
            )
        assert result is not None
        assert "Sé" in result.display_name
        assert result.place_type == "station"

    async def test_sends_user_agent(self) -> None:
        """The configured ``User-Agent`` reaches the wire."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["ua"] = request.headers.get("user-agent", "")
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(http_client=client, user_agent="myapp/1.0")
            await backend.geocode("São Paulo")
        assert seen["ua"] == "myapp/1.0"


class TestAddressDetails:
    async def test_reverse_reports_every_address_field(self) -> None:
        """The Teresina payload fills all six fields of ``GeocodeAddress``."""
        payload = _payload("nominatim_reverse_teresina.json")
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-5.0892, longitude=-42.8019),
            )
        assert result is not None
        address = result.address
        assert isinstance(address, GeocodeAddress)
        assert address.city == "Teresina"
        assert address.state == "Piauí"
        assert address.state_code == "PI"
        assert address.country == "Brasil"
        assert address.country_code == "BR"
        assert address.postcode == "64001-490"

    async def test_city_falls_back_to_town(self) -> None:
        """Coivaras/PI carries ``town`` and no ``city`` key at all."""
        payload = _payload("nominatim_reverse_coivaras.json")
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-4.9842, longitude=-42.2769),
            )
        assert result is not None
        address = result.address
        assert isinstance(address, GeocodeAddress)
        assert address.city == "Coivaras"
        assert address.state == "Piauí"
        assert address.state_code == "PI"
        assert address.postcode == "64335-000"

    async def test_city_prefers_town_over_village(self) -> None:
        """São José da Tenda answers with three settlement keys at once.

        The outer settlement (its town) is the city a service wants to
        store, not the village inside it.
        """
        async with _client(
            lambda r: httpx.Response(
                200,
                json=_payload("nominatim_reverse_sao_jose_da_tenda.json"),
            )
        ) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-7.8168485, longitude=-42.581098),
            )
        assert result is not None
        address = result.address
        assert isinstance(address, GeocodeAddress)
        assert address.city == "Socorro do Piauí"
        assert address.state_code == "PI"
        assert address.postcode is None

    async def test_city_falls_back_to_village(self) -> None:
        """The recorded São José da Tenda payload with its ``town`` key removed.

        Only the removal is derived: the rest of the payload, including the
        ``village`` and ``hamlet`` keys, is what the server answered.
        """
        payload = deepcopy(_payload("nominatim_reverse_sao_jose_da_tenda.json"))
        del payload["address"]["town"]
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-7.8168485, longitude=-42.581098),
            )
        assert result is not None
        address = result.address
        assert isinstance(address, GeocodeAddress)
        assert address.city == "São José da Tenda"
        assert address.state_code == "PI"

    async def test_state_code_is_none_without_the_iso_key(self) -> None:
        """The recorded Coivaras payload with ``ISO3166-2-lvl4`` removed."""
        payload = deepcopy(_payload("nominatim_reverse_coivaras.json"))
        del payload["address"]["ISO3166-2-lvl4"]
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-4.9842, longitude=-42.2769),
            )
        assert result is not None
        address = result.address
        assert isinstance(address, GeocodeAddress)
        assert address.state == "Piauí"
        assert address.state_code is None

    async def test_address_is_none_without_an_address_object(self) -> None:
        """The recorded Teresina payload with its ``address`` object removed."""
        payload = deepcopy(_payload("nominatim_reverse_teresina.json"))
        del payload["address"]
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-5.0892, longitude=-42.8019),
            )
        assert result is not None
        assert result.address is None

    async def test_reverse_sends_addressdetails(self) -> None:
        """``reverse`` asks the server for the address object."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=_payload("nominatim_reverse_teresina.json"))

        async with _client(handler) as client:
            backend = NominatimBackend(http_client=client)
            await backend.reverse(Coordinate(latitude=-5.0892, longitude=-42.8019))
        assert seen["addressdetails"] == "1"
        assert seen["format"] == "jsonv2"

    async def test_geocode_sends_addressdetails(self) -> None:
        """``geocode`` asks for the address object and parses what comes back."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(
                200,
                json=[_payload("nominatim_reverse_teresina.json")],
            )

        async with _client(handler) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.geocode("Teresina")
        assert seen["addressdetails"] == "1"
        assert seen["format"] == "jsonv2"
        assert result is not None
        assert result.address is not None
        assert result.address.city == "Teresina"


class TestBoundingBoxParsing:
    async def test_geocode_parses_recorded_bounding_box(self) -> None:
        """Recorded Teresina payload fills ``bounding_box`` as [s, n, w, e]."""
        results = [_payload("nominatim_reverse_teresina.json")]
        async with _client(lambda r: httpx.Response(200, json=results)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.geocode("Teresina")
        assert result is not None
        assert result.bounding_box == BoundingBox(
            min_latitude=-5.0894414,
            max_latitude=-5.0890157,
            min_longitude=-42.8021093,
            max_longitude=-42.8017034,
        )
        assert result.bounding_box.contains(result.coordinate)

    async def test_reverse_parses_recorded_municipality_bounding_box(self) -> None:
        """Recorded Coivaras payload carries the municipality bounding box."""
        payload = _payload("nominatim_reverse_coivaras.json")
        async with _client(lambda r: httpx.Response(200, json=payload)) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.reverse(
                Coordinate(latitude=-4.9842, longitude=-42.2769),
            )
        assert result is not None
        assert result.bounding_box == BoundingBox(
            min_latitude=-5.2973016,
            max_latitude=-4.9379946,
            min_longitude=-42.3900658,
            max_longitude=-42.1511663,
        )

    async def test_missing_bounding_box_returns_none(self) -> None:
        """Absence of ``boundingbox`` yields ``bounding_box=None`` without failing."""
        payload = deepcopy(_payload("nominatim_reverse_teresina.json"))
        del payload["boundingbox"]
        async with _client(lambda r: httpx.Response(200, json=[payload])) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.geocode("Teresina")
        assert result is not None
        assert result.bounding_box is None

    @pytest.mark.parametrize(
        "raw_bbox",
        [
            None,
            "not-a-list",
            ["-5.0", "-4.9", "-42.8"],
            ["-5.0", "-4.9", "-42.8", "-42.7", "0.0"],
            ["bad", "-4.9", "-42.8", "-42.7"],
            [True, False, "-42.8", "-42.7"],
            ["NaN", "-4.9", "-42.8", "-42.7"],
            ["-95.0", "-4.9", "-42.8", "-42.7"],
            ["-4.9", "-5.0", "-42.8", "-42.7"],
            ["-5.0", "-4.9", "-42.7", "-42.8"],
        ],
    )
    async def test_malformed_bounding_box_degrades_to_none(
        self,
        raw_bbox: object,
    ) -> None:
        """Invalid ``boundingbox`` payloads degrade to ``None`` instead of failing."""
        payload = deepcopy(_payload("nominatim_reverse_teresina.json"))
        payload["boundingbox"] = raw_bbox
        async with _client(lambda r: httpx.Response(200, json=[payload])) as client:
            backend = NominatimBackend(http_client=client)
            result = await backend.geocode("Teresina")
        assert result is not None
        assert result.bounding_box is None

    async def test_cached_geocoding_backend_round_trips_bounding_box(self) -> None:
        """``CachedGeocodingBackend`` preserves ``bounding_box`` across cache hits."""
        results = [_payload("nominatim_reverse_teresina.json")]
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(200, json=results)

        async with _client(handler) as client:
            cached = CachedGeocodingBackend(
                backend=NominatimBackend(http_client=client),
                store=InMemoryGeocodeCacheStore(),
            )
            first = await cached.geocode("Teresina")
            second = await cached.geocode("Teresina")
        assert len(calls) == 1
        assert first is not None
        assert second is not None
        assert second.bounding_box == first.bounding_box
        assert second.bounding_box is not None

    async def test_fake_geocoding_backend_accepts_optional_bounding_box(self) -> None:
        """``FakeGeocodingBackend`` stays compatible and stores optional bboxes."""
        bbox = BoundingBox(
            min_latitude=-23.6,
            max_latitude=-23.5,
            min_longitude=-46.7,
            max_longitude=-46.6,
        )
        fake = FakeGeocodingBackend()
        fake.add_place(
            "São Paulo",
            Coordinate(latitude=-23.5505, longitude=-46.6333),
            bounding_box=bbox,
        )
        assert isinstance(fake, GeocodingBackend)
        result = await fake.geocode("São Paulo")
        assert result is not None
        assert result.bounding_box == bbox


class TestNominatimSearchFilters:
    async def test_constructor_defaults_sent_normalized(self) -> None:
        """Constructor ``country_codes`` and ``feature_type`` reach ``/search``."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(
                http_client=client,
                country_codes=["BR", " AR "],
                feature_type="settlement",
            )
            assert isinstance(backend, GeocodingBackend)
            assert backend.country_codes == "br,ar"
            assert backend.feature_type == "settlement"
            await backend.geocode("Teresina")
        assert seen["countrycodes"] == "br,ar"
        assert seen["featureType"] == "settlement"

    async def test_country_codes_accepts_string_normalized_to_lowercase(self) -> None:
        """A single or comma-separated string is lowercased and trimmed."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(http_client=client, country_codes=" BR , PT ")
            await backend.geocode("Lisboa")
        assert seen["countrycodes"] == "br,pt"

    async def test_per_call_override_replaces_constructor_defaults(self) -> None:
        """Keyword overrides on ``geocode`` win over constructor defaults."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(
                http_client=client,
                country_codes="BR",
                feature_type="city",
            )
            await backend.geocode(
                "Buenos Aires",
                country_codes=("AR", "UY"),
                feature_type="settlement",
            )
        assert seen["countrycodes"] == "ar,uy"
        assert seen["featureType"] == "settlement"

    async def test_empty_per_call_override_clears_constructor_defaults(self) -> None:
        """Passing empty string or sequence omits the filter for that call."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(
                http_client=client,
                country_codes="BR",
                feature_type="settlement",
            )
            await backend.geocode("Paris", country_codes=(), feature_type="")
        assert "countrycodes" not in seen
        assert "featureType" not in seen

    async def test_omits_optional_filters_when_unset(self) -> None:
        """Unset filters are not sent on the query string."""
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(dict(request.url.params))
            return httpx.Response(200, json=[])

        async with _client(handler) as client:
            backend = NominatimBackend(http_client=client)
            await backend.geocode("Teresina")
        assert "countrycodes" not in seen
        assert "featureType" not in seen
