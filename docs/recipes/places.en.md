---
description: "Use to query points of interest (POIs) from OpenStreetMap via the Overpass API; covers PlacesBackend, PlaceSchema, radius and bounding-box search, osm_id tags and FakePlacesBackend."
---

# Places and POIs (Overpass)

Need to list restaurants, pharmacies, bakeries or shops near a coordinate — or
across a whole map quadrant — without paying for a commercial maps API?
`tempest_fastapi_sdk.geo` ships three composable pieces:

- **`PlaceSchema`** — normalized point-of-interest schema with optional fields
  shared across providers (Overpass, Google Places, scrapers), plus `raw_data`
  preserving the provider payload.
- **`PlacesBackend`** (and **`BoundingBoxPlacesBackend`**) — `@runtime_checkable`
  protocols that decouple your domain services from the concrete POI backend.
- **`OverpassPlacesBackend`** — async OpenStreetMap Overpass API client with
  radius search (`search_nearby`), bounding-box search (`search_bbox`), single
  element tag lookup (`fetch_tags`), strict validation against Overpass QL
  injection and exponential backoff retries.

No extra dependency is needed: `httpx` is already in the SDK's base install.

## Radius search (`search_nearby`)

Use `search_nearby` when you have a center coordinate (such as a user's
location) and want named shops and amenities within a radius in meters.

```python
import httpx

from tempest_fastapi_sdk.geo import (
    Coordinate,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def find_nearby() -> list[PlaceSchema]:
    """Fetch named POIs within 600 m of Praça da Sé."""
    origin = Coordinate(latitude=-23.5505, longitude=-46.6333)
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="my-app/1.0 (https://my-app.example.com)",
            client=client,
        )
        return await backend.search_nearby(origin, radius_m=600, timeout_s=45)
```

If you omit `client=`, `OverpassPlacesBackend` creates and closes its own
internal `httpx.AsyncClient` when used as an async context manager:

```python
from tempest_fastapi_sdk.geo import (
    Coordinate,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def find_with_owned_client() -> list[PlaceSchema]:
    """Let the backend manage the lifecycle of its internal HTTP client."""
    origin = Coordinate(latitude=-23.5505, longitude=-46.6333)
    async with OverpassPlacesBackend(
        user_agent="my-app/1.0 (https://my-app.example.com)",
    ) as backend:
        return await backend.search_nearby(origin, radius_m=800)
```

The generated Overpass QL queries `node` and `way` elements matching
`["name"]["shop"]` and `["name"]["amenity"~...]` and finishes with
`out center;`. For `way` elements, `parse_overpass_places` reads
`center.lat`/`center.lon` automatically and drops unnamed elements.

## Bounding-box search (`search_bbox`)

Use `search_bbox` to fetch an entire map viewport or neighborhood tile in a
single request, minimizing calls against the public Overpass server.

```python
import httpx

from tempest_fastapi_sdk.geo import (
    BoundingBox,
    OverpassPlacesBackend,
    PlaceSchema,
)


async def find_in_box() -> list[PlaceSchema]:
    """Fetch named POIs inside an axis-aligned bounding box."""
    box = BoundingBox(
        min_latitude=-23.56,
        max_latitude=-23.54,
        min_longitude=-46.65,
        max_longitude=-46.62,
    )
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="my-app/1.0 (https://my-app.example.com)",
            client=client,
            amenity_types=("cafe", "restaurant", "pharmacy"),
        )
        return await backend.search_bbox(box, timeout_s=120)
```

`BoundingBox` is serialized in Overpass QL order `(south, west, north, east)` =
`(min_latitude, min_longitude, max_latitude, max_longitude)`. Pass
`amenity_types=()` to query only `shop` elements.

## Fetch tags for one element (`fetch_tags`)

Use `fetch_tags` when you already stored a place's `external_id` (such as
`"node/123456"` or `"way/789012"`) and want its full OpenStreetMap tags
(`opening_hours`, `cuisine`, `wheelchair`, and so on).

```python
import httpx

from tempest_fastapi_sdk.geo import OverpassPlacesBackend


async def load_place_tags(osm_id: str) -> dict[str, str]:
    """Fetch the raw OSM tag dictionary for a single element."""
    async with httpx.AsyncClient() as client:
        backend = OverpassPlacesBackend(
            user_agent="my-app/1.0 (https://my-app.example.com)",
            client=client,
        )
        return await backend.fetch_tags(osm_id, timeout_s=30)
```

`osm_id` must match `node/<id>`, `way/<id>` or `relation/<id>` with a positive
ASCII integer id. Malformed strings and Overpass QL injection attempts raise
`ValueError` before any network I/O. Every entry in `amenity_types` is likewise
validated against `^[a-z0-9_]+$`.

## Pure parser (`parse_overpass_places`)

Use `parse_overpass_places` when you already hold a decoded Overpass JSON
payload (from cache, disk or test fixtures) and want `list[PlaceSchema]` with
no I/O.

```python
from pydantic import JsonValue

from tempest_fastapi_sdk.geo import PlaceSchema, parse_overpass_places

payload: dict[str, JsonValue] = {
    "elements": [
        {
            "type": "way",
            "id": 987654,
            "center": {"lat": -23.5614, "lon": -46.6559},
            "tags": {
                "name": "Central Bakery",
                "shop": "bakery",
                "addr:street": "Av. Paulista",
                "addr:housenumber": "1000",
                "addr:suburb": "Bela Vista",
                "addr:city": "São Paulo",
                "addr:state": "SP",
                "addr:postcode": "01310-100",
                "contact:phone": "+55 11 3000-0000",
                "contact:website": "https://bakery.example.com",
            },
        }
    ]
}

places: list[PlaceSchema] = parse_overpass_places(payload)
```

Each `PlaceSchema` receives `source="overpass"`, `external_id=f"{type}/{id}"`,
an address assembled from `addr:street`, `addr:housenumber`, `addr:suburb` (or
`addr:neighbourhood`), `addr:city`, `addr:state` and `addr:postcode`, phone
from `phone`/`contact:phone`, website from `website`/`contact:website`,
categories from `shop`/`amenity`, and the full element in `raw_data`.

## `PlacesBackend` protocol and testing with `FakePlacesBackend`

Type your services against `PlacesBackend` so the POI provider is swappable,
and inject `FakePlacesBackend` in unit tests for offline Haversine radius and
bounding-box filtering.

```python
from tempest_fastapi_sdk.geo import Coordinate, PlacesBackend, PlaceSchema
from tempest_fastapi_sdk.testing.fakes import FakePlacesBackend


async def list_nearby_cafes(
    backend: PlacesBackend,
    center: Coordinate,
) -> list[str]:
    """Return names of cafes within 500 m of ``center``."""
    places: list[PlaceSchema] = await backend.search_nearby(center, radius_m=500)
    return [place.name for place in places if "cafe" in place.categories]


async def test_example() -> list[str]:
    """Exercise the service completely offline with FakePlacesBackend."""
    center = Coordinate(latitude=-23.5505, longitude=-46.6333)
    fake = FakePlacesBackend(
        [
            PlaceSchema(
                source="overpass",
                external_id="node/1",
                name="Square Coffee",
                coordinate=center,
                categories=["cafe"],
            )
        ]
    )
    return await list_nearby_cafes(fake, center)
```

`FakePlacesBackend` records `nearby_queries`, `bbox_queries`, `tag_queries` and
`calls`, and supports `add_place(...)`, `add_tags(...)` and `fail_next(...)`.

## Public Overpass limits and retries

The public endpoint at `https://overpass-api.de/api/interpreter` enforces usage
policies that `OverpassPlacesBackend` guards by default:

!!! warning "Public instance usage policy"
    - **Explicit `User-Agent` required:** public Overpass returns HTTP `406`
      for blank or generic agents like `python-httpx` and `curl`. The
      constructor rejects them with `ValueError` up front.
    - **Rate limiting and transient overload (`429`, `502`, `503`, `504`):**
      by default the backend retries up to 3 times with exponential backoff via
      `RetryPolicy`. Supply a custom `RetryPolicy` or inject a configured
      `HTTPClient` with a circuit breaker.
    - **Large areas:** prefer `search_bbox` per tile or self-host Overpass for
      sustained high-volume workloads.

```python
from tempest_fastapi_sdk.geo import (
    DEFAULT_OVERPASS_RETRY_STATUSES,
    OverpassPlacesBackend,
)
from tempest_fastapi_sdk.utils.retry import RetryPolicy

policy = RetryPolicy(
    max_attempts=4,
    backoff_initial_seconds=1.5,
    backoff_max_seconds=12.0,
    retry_statuses=DEFAULT_OVERPASS_RETRY_STATUSES,
)
backend = OverpassPlacesBackend(
    user_agent="my-app/1.0 (contact@my-app.example.com)",
    retry_policy=policy,
)
```

See the full API reference at [`tempest_fastapi_sdk.geo`](../../../reference/web-ui-utils/geo/).

## Recap

- **`PlaceSchema`** normalizes POIs across providers with optional fields and
  `raw_data`.
- **`PlacesBackend`** (and **`BoundingBoxPlacesBackend`**) decouples domain
  services from any specific places API.
- **`OverpassPlacesBackend`** supports radius (`search_nearby`), bounding-box
  (`search_bbox`) and `osm_id` tag (`fetch_tags`) queries while enforcing an
  identifying `user_agent` and validating `amenity_types` and `osm_id` against
  Overpass QL injection.
- **`FakePlacesBackend`** replaces the network in tests with real spatial
  filtering and `fail_next` failure steering.
