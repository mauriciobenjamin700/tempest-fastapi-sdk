# Geolocation (distance + time)

Need to know **how many km** separate two points and **how long** the trip
takes by car, motorcycle, or bus — without paying for a maps API? The
`tempest_fastapi_sdk.geo` module solves it in two layers that share the same
schemas:

- **Offline heuristic** — pure math, zero dependencies, zero network.
  Straight-line distance (Haversine) scaled by a circuity factor, and time
  from the mode's average speed. Instant and approximate.
- **Real routing** — `OSRMBackend` talks to an
  [OSRM](https://project-osrm.org/) server (open-source, free, self-hostable
  or the public demo server). Gives true road geometry.

!!! info "The core comes from `tempest-geo`"
    Since 1.3.5 it lives in [`tempest-geo`](https://mauriciobenjamin700.github.io/tempest-geo/en/), which the SDK installs (`httpx` included) and
    re-exports: these imports serve the same objects. Outside FastAPI, in Django or a script, use it
    directly ([Django recipe](https://mauriciobenjamin700.github.io/tempest-geo/en/recipes/django/)). The `[geo]` extra records the intent:

```bash
uv add "tempest-fastapi-sdk[geo]"
```

!!! info "No paid API"
    The offline layer makes no network calls at all. OSRM is free software — use the public demo
    server or run your own (`docker run osrm/osrm-backend`). No paid key on either path.

## Straight-line distance

`haversine_km` takes two `Coordinate`s (latitude/longitude in decimal
degrees, validated by `LatitudeField`/`LongitudeField`) and returns the
great-circle distance in km — the "as the crow flies" distance, no roads:

```python
from tempest_fastapi_sdk.geo import Coordinate, haversine_km

sao_paulo = Coordinate(latitude=-23.5505, longitude=-46.6333)
rio = Coordinate(latitude=-22.9068, longitude=-43.1729)

km: float = haversine_km(sao_paulo, rio)
print(round(km, 1))  # 360.7
```

## Offline estimate (distance + time per mode)

`estimate_travel` turns the straight line into a road estimate: it multiplies
the distance by the **circuity factor** (how much longer the real road is
than the straight line, ~1.3 by default) and computes the time from the car's
average speed, scaled by the mode factor.

```python
from tempest_fastapi_sdk.geo import (
    Coordinate,
    TravelEstimate,
    TravelModeEnum,
    estimate_travel,
)

origin = Coordinate(latitude=-23.5505, longitude=-46.6333)
destination = Coordinate(latitude=-23.5015, longitude=-46.6553)

by_car: TravelEstimate = estimate_travel(origin, destination, TravelModeEnum.CAR)
by_bus: TravelEstimate = estimate_travel(origin, destination, TravelModeEnum.BUS)

print(by_car.distance_km, by_car.duration_minutes)   # 7.659817427032203 9.191780912438643
print(by_bus.duration_minutes)                        # larger (bus stops)
print(by_car.source)                                  # "heuristic"
```

The defaults are tunable per call:

```python
from tempest_fastapi_sdk.geo import Coordinate, TravelModeEnum, estimate_travel

destination = Coordinate(latitude=-7.9899, longitude=-34.8386)
origin = Coordinate(latitude=-8.0476, longitude=-34.8770)
estimate_travel(
    origin,
    destination,
    TravelModeEnum.MOTORCYCLE,
    circuity_factor=1.4,       # windier road
    car_speed_kmh=70.0,        # highway leg
)
```

!!! note "Motorcycle and bus derive from the car"
    A single map, `DEFAULT_MODE_DURATION_FACTORS`, defines how much slower or
    faster each mode is versus the car (bus ~1.6x for stops, motorcycle
    ~0.95x). It scales **both** paths — the heuristic (via speed) and OSRM
    (via duration) — so everything works even against a car-only profile.

## Real routing with OSRM

`OSRMBackend` follows the SDK pattern: you **inject** the
`httpx.AsyncClient` (the SDK does not open or close connections for you) and
it returns the same `TravelEstimate`, now with `source="osrm"` and the real
road distance.

```python
import httpx

from tempest_fastapi_sdk.geo import Coordinate, OSRMBackend, TravelModeEnum

origin = Coordinate(latitude=-23.5505, longitude=-46.6333)
destination = Coordinate(latitude=-22.9068, longitude=-43.1729)


async def route() -> None:
    """Query the real route via an OSRM server."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        backend = OSRMBackend(http_client=client)  # public demo by default
        estimate = await backend.route(origin, destination, mode=TravelModeEnum.CAR)
        print(estimate.distance_km, estimate.duration_minutes)
```

`OSRMBackend` satisfies the `RoutingBackend` Protocol, so you can swap it for
a mock in tests or another implementation without touching the call site.

!!! warning "Demo server = car only"
    The public demo (`router.project-osrm.org`) exposes only the car profile
    and is rate-limited. Motorcycle and bus reuse the car distance and scale
    the duration by the mode factor. For real motorcycle/bus profiles, run a
    self-hosted OSRM with your own data and point `base_url` at it.

## Choosing a layer

| You need... | Use |
| --- | --- |
| Fast, offline, "roughly" | `estimate_travel` (heuristic) |
| Real road distance/time | `OSRMBackend.route` |
| Just the straight line (radius, proximity) | `haversine_km` |

A common pattern: try OSRM and fall back to the heuristic if the network fails.

```python
from tempest_fastapi_sdk.geo import OSRMBackend, TravelEstimate, estimate_travel


async def estimate(origin, destination, mode, client) -> TravelEstimate:
    """Real route when possible; otherwise the offline estimate."""
    try:
        return await OSRMBackend(http_client=client).route(
            origin, destination, mode=mode
        )
    except RuntimeError:
        return estimate_travel(origin, destination, mode)
```

## Integrated example: delivery ETA (layered FastAPI)

A real service wants an endpoint that takes origin, destination, and mode
and returns distance + time, trying OSRM's real route and falling back to
the offline heuristic if the network fails. It follows the SDK's layered
architecture (schema → service → controller → router → dependency).

### Request/response schemas

```python
# src/schemas/geo.py
from tempest_fastapi_sdk.geo import Coordinate, TravelEstimate, TravelModeEnum
from tempest_fastapi_sdk.schemas.base import BaseSchema


class RouteRequestSchema(BaseSchema):
    """A route-estimate request between two points.

    Attributes:
        origin: Start coordinate.
        destination: End coordinate.
        mode: Desired travel mode.
    """

    origin: Coordinate
    destination: Coordinate
    mode: TravelModeEnum = TravelModeEnum.CAR


# The response is the SDK's own TravelEstimate — nothing to redefine.
RouteResponseSchema = TravelEstimate
```

### Service — business logic + fallback

```python
# src/services/geo.py
from tempest_fastapi_sdk.geo import (
    Coordinate,
    RoutingBackend,
    TravelEstimate,
    TravelModeEnum,
    estimate_travel,
)


class GeoService:
    """Estimates travel distance and time between two points.

    Uses a `RoutingBackend` (OSRM) for the real route and falls back to the
    offline heuristic when the backend fails, so the endpoint never 5xxs
    just because the routing server hiccuped.
    """

    def __init__(self, routing: RoutingBackend) -> None:
        """Initialize the service.

        Args:
            routing: A routing backend (e.g. `OSRMBackend`).
        """
        self.routing: RoutingBackend = routing

    async def estimate(
        self,
        origin: Coordinate,
        destination: Coordinate,
        mode: TravelModeEnum = TravelModeEnum.CAR,
    ) -> TravelEstimate:
        """Estimate the trip, real route with an offline fallback.

        Args:
            origin: Start coordinate.
            destination: End coordinate.
            mode: Travel mode.

        Returns:
            The `TravelEstimate` — `source="osrm"` when the real route
            answered, `source="heuristic"` on the fallback.
        """
        try:
            return await self.routing.route(origin, destination, mode=mode)
        except RuntimeError:
            return estimate_travel(origin, destination, mode)
```

### Controller — thin pass-through (room for orchestration)

```python
# src/controllers/geo.py
from src.schemas.geo import RouteRequestSchema
from src.services.geo import GeoService
from tempest_fastapi_sdk.geo import TravelEstimate


class GeoController:
    """Orchestrates `GeoService` for the routers."""

    def __init__(self, service: GeoService) -> None:
        """Initialize the controller.

        Args:
            service: The geolocation service.
        """
        self.service: GeoService = service

    async def estimate_route(self, payload: RouteRequestSchema) -> TravelEstimate:
        """Estimate a route from the validated payload.

        Args:
            payload: Origin, destination and mode.

        Returns:
            The travel estimate.
        """
        return await self.service.estimate(
            payload.origin, payload.destination, payload.mode
        )
```

### Dependency — injects the shared httpx client

```python
# src/api/dependencies/services.py
from collections.abc import AsyncIterator

import httpx
from fastapi import Depends

from src.controllers.geo import GeoController
from src.services.geo import GeoService
from tempest_fastapi_sdk.geo import OSRMBackend


async def get_geo_controller() -> AsyncIterator[GeoController]:
    """Provide a `GeoController` with a short-lived httpx client.

    Yields:
        A ready-to-use controller; the client closes when done.
    """
    async with httpx.AsyncClient(timeout=10.0) as client:
        backend = OSRMBackend(http_client=client)
        yield GeoController(GeoService(backend))
```

!!! tip "Reuse the client across requests"
    Opening an `httpx.AsyncClient` per request is simple but costs
    handshakes. In production, create one client in the app `lifespan`,
    stash it on `app.state`, and inject it into `OSRMBackend` — the SDK
    never closes the client you pass, so lifecycle is yours to own.

### Router — HTTP only

```python
# src/api/routers/geo.py
from fastapi import APIRouter, Depends

from src.api.dependencies.services import get_geo_controller
from src.controllers.geo import GeoController
from src.schemas.geo import RouteRequestSchema
from tempest_fastapi_sdk.geo import TravelEstimate

router = APIRouter(prefix="/api/geo", tags=["geo"])


@router.post("/estimate")
async def estimate_route(
    payload: RouteRequestSchema,
    controller: GeoController = Depends(get_geo_controller),
) -> TravelEstimate:
    """Estimate distance and time between two points per mode."""
    return await controller.estimate_route(payload)
```

A `POST /api/geo/estimate` with origin/destination/mode returns
`{"mode": "...", "distance_km": ..., "duration_minutes": ..., "source": ...}`.

## Radius filter and neighbours (in memory)

With no routing server, the geometry helpers filter and rank by
proximity. `within_radius` returns what's inside the radius; `nearest`
returns the `k` closest. Both take `key=` to extract a `Coordinate` from
your own objects:

```python
from dataclasses import dataclass

from tempest_fastapi_sdk.geo import Coordinate, nearest, within_radius


@dataclass
class Store:
    """A store of yours, holding its coordinate in a field of its own."""

    name: str
    location: Coordinate


store_a = Store("Boa Viagem", Coordinate(latitude=-8.0476, longitude=-34.8770))
store_b = Store("Olinda", Coordinate(latitude=-7.9899, longitude=-34.8386))
store_c = Store("Jaboatão", Coordinate(latitude=-8.1130, longitude=-34.9060))

center = Coordinate(latitude=-23.55, longitude=-46.63)
stores = [store_a, store_b, store_c]

near = within_radius(center, stores, 5.0, key=lambda s: s.location)
top3 = nearest(center, stores, k=3, key=lambda s: s.location)
```

!!! note "The radius is a cheap pre-filter"
    Straight-line distance underestimates road distance: use a radius a bit
    larger than the target and refine with `estimate_travel`/OSRM only on
    the finalists.

## Radius search in the database (`GeoRepositoryMixin`)

To search a radius straight from the database, mix `GeoPointMixin` into
the model and `GeoRepositoryMixin` into the repository. `nearby` runs a
**bounding-box pre-filter in SQL** (indexed) and refines with Haversine in
Python:

```python
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.geo import Coordinate, GeoPointMixin, GeoRepositoryMixin


class StoreModel(GeoPointMixin, BaseModel):
    __tablename__ = "stores"
    name: Mapped[str] = mapped_column(String(120))


class StoreRepository(GeoRepositoryMixin, BaseRepository[StoreModel]):
    ...


async def nearby_stores(repo: StoreRepository, center: Coordinate) -> list[StoreModel]:
    # Active stores within 5 km, nearest first, at most 20.
    return await repo.nearby(
        center,
        radius_km=5.0,
        extra_filters={"is_active": True},
        limit=20,
    )
```

!!! tip "PostGIS when the volume grows"
    On Postgres + the PostGIS extension, swap in `PostGISRepositoryMixin`:
    `nearby` pushes the filter and distance sort into the database via
    `ST_DWithin` / `ST_Distance` — no extra Python dependency. The
    signature is **not** the same: the PostGIS `nearby` takes `center`,
    `radius_km`, `limit`, `latitude_field` and `longitude_field`, with no
    `extra_filters` (the example above, with `is_active`, does not run on
    it), and the mixin has no `paginate_nearby`.

## Paginating a radius search in the database (`paginate_nearby`)

`nearby` loads the whole bounding box and sorts in Python — great for "the 20
closest stores", poor for a **paginated listing**: page 3 of a radius search
would mean fetching everything and slicing it in memory. `paginate_nearby`
keeps it all in the database: the Haversine distance becomes a **SQL
expression** (`haversine_distance_sql`), the radius becomes a `WHERE` on it
(behind the bounding-box pre-filter the index covers), and sorting, `COUNT`
and `OFFSET`/`LIMIT` run there. No PostGIS — it works on plain PostgreSQL and
on SQLite.

```python
import asyncio

from sqlalchemy import Float, String
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column
from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.geo import Coordinate, GeoRepositoryMixin


class EventModel(BaseModel):
    __tablename__ = "events_nearby_demo"

    name: Mapped[str] = mapped_column(String(80))
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)


class EventRepository(GeoRepositoryMixin, BaseRepository[EventModel]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=EventModel)


async def main() -> None:
    """Run this example."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(EventModel.metadata.create_all)
    async with AsyncSession(engine) as session:
        repo = EventRepository(session)
        await repo.add_all(
            [
                EventModel(name="Sé", latitude=-23.5505, longitude=-46.6333),
                EventModel(name="Paulista", latitude=-23.5614, longitude=-46.6559),
                EventModel(name="Santos", latitude=-23.9608, longitude=-46.3336),
                EventModel(name="Rio", latitude=-22.9068, longitude=-43.1729),
                EventModel(name="No pin", latitude=None, longitude=None),
            ],
        )
        center = Coordinate(latitude=-23.5505, longitude=-46.6333)
        page = await repo.paginate_nearby(center, 100.0, page=1, page_size=2)
        for event, distance_km in page["items"]:
            print(f"{event.name}: {distance_km:.1f} km")
        print(page["total"], page["pages"])
    await engine.dispose()


asyncio.run(main())
```

Output:

```text
Sé: 0.0 km
Paulista: 2.6 km
3 2
```

Piece by piece:

- The return value is the **SDK pagination envelope** (`items`, `total`,
  `page`, `page_size`, `pages`) — the same shape as `paginate`. Each item is a
  `NearbyMatch`, a named tuple `(row, distance_km)`: unpack it in the `for` or
  read it by name (`match.row`, `match.distance_km`). The distance is the one
  the database computed and sorted by, so it never disagrees with the order.
- A row whose latitude or longitude is `NULL` never matches ("No pin" was left
  out). Ties on distance break on `id`, so pages are stable.
- `extra_filters=` (the `paginate` vocabulary), `where=` (a `Q`) and `query=`
  (your own `select` whose first entity is the model) are ANDed with the
  radius. `latitude_field=`/`longitude_field=` point at columns with other
  names; a name that is not a mapped column raises `ValueError`.
- `page_size` honours the repository's `max_page_size` when declared
  (`PageSizeTooLargeException`). See
  [Pagination](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/database/pagination.md#which-columns-sort-and-how-many-rows-fit-in-a-page).

To return this from a route, map each pair to the response schema and reuse
the envelope's metadata:

```python
from typing import Any

from pydantic import Field
from tempest_fastapi_sdk import BaseSchema
from tempest_fastapi_sdk.schemas import BasePaginationSchema


class EventNearbyResponse(BaseSchema):
    """An event with its distance to the searched point."""

    name: str = Field(description="Event name.")
    distance_km: float = Field(description="Distance in km.")


def to_response(page: dict[str, Any]) -> BasePaginationSchema[EventNearbyResponse]:
    """Map a paginate_nearby result to the API envelope."""
    return BasePaginationSchema[EventNearbyResponse](
        items=[
            EventNearbyResponse(name=row.name, distance_km=distance_km)
            for row, distance_km in page["items"]
        ],
        total=page["total"],
        page=page["page"],
        page_size=page["page_size"],
        pages=page["pages"],
    )
```

!!! info "Technical details: the expression and the clamp"
    `haversine_distance_sql(lat, lng, center)` uses only `sin`, `cos`, `asin`,
    `sqrt` and arithmetic — degrees become radians by multiplying with a
    constant, so not even `radians()` is required. SQLite needs its math
    functions compiled in (`SQLITE_ENABLE_MATH_FUNCTIONS`, 3.35+). Check
    yours with `SELECT sin(1), asin(1), sqrt(4)` — the SQLite 3.47.1 inside the
    CPython 3.13.3 that `uv` installs (python-build-standalone) answers it.

    The Haversine term goes past 1 through floating-point error: for random
    antipodal pairs it came out as `1.0000000000000002` in about 4% of
    2,000,000 draws, on PostgreSQL 16 and on SQLite. `sqrt` rounds that value
    back to `1.0`, but `asin` above 1 is `NULL` on SQLite and
    `ERROR: input is out of range` on PostgreSQL — so the term is clamped to
    `[0, 1]` with a `CASE` first, and the result does not depend on that
    rounding.

!!! warning "Antimeridian"
    As with `nearby`, the bounding box is clamped at ±180 longitude: a circle
    crossing the antimeridian misses the far side.

## Geocoding (address <-> coordinate)

Use `NominatimBackend` to resolve address <-> coordinate via OpenStreetMap
Nominatim with no paid key, optional `country_codes` (`countrycodes`) and
`feature_type` (`featureType`) filters on the constructor or per call, and
`hit.bounding_box` parsed from the response:

```python
import asyncio
import httpx
from tempest_fastapi_sdk.geo import Coordinate, NominatimBackend


async def main() -> None:
    """Run this example."""
    async with httpx.AsyncClient() as client:
        geocoder = NominatimBackend(
            http_client=client, user_agent="my-app/1.0",
            country_codes=["BR"], feature_type="settlement",
        )
        hit = await geocoder.geocode("Teresina")
        if hit:
            print(hit.coordinate, hit.display_name, hit.bounding_box)
        other = await geocoder.geocode("Lisboa", country_codes="pt", feature_type="")
        place = await geocoder.reverse(Coordinate(latitude=-23.561, longitude=-46.656))
        print(other, place)


asyncio.run(main())
```

!!! warning "Public Nominatim usage policy"
    `nominatim.openstreetmap.org` requires a descriptive `User-Agent` and
    caps you at ~1 req/s. On a request path, wrap the backend with
    [`CachedGeocodingBackend`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/web-ui-utils/geo/#tempest_fastapi_sdk.geo.CachedGeocodingBackend)
    — the section below builds that cache — or run your own instance before
    scaling up.

## Geocoding cache (`CachedGeocodingBackend`)

That policy is why geocoding on a request path must be cached — and the rule
holds for any address provider, paid or not: geocoding is the kind of call
the same address asks for again. `CachedGeocodingBackend` wraps any
[`GeocodingBackend`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/web-ui-utils/geo/#tempest_fastapi_sdk.geo.GeocodingBackend)
— the `NominatimBackend`, the test's `FakeGeocodingBackend`, a paid provider
client — and serves hits from the cache without touching the backend:

```python
import asyncio

import httpx

from tempest_fastapi_sdk.geo import (
    CachedGeocodingBackend,
    Coordinate,
    InMemoryGeocodeCacheStore,
    NominatimBackend,
)


async def main() -> None:
    """Run this example."""
    async with httpx.AsyncClient() as client:
        geocoder = NominatimBackend(http_client=client, user_agent="my-app/1.0")
        cached = CachedGeocodingBackend(
            backend=geocoder,
            store=InMemoryGeocodeCacheStore(),
        )
        for _ in range(10):
            await cached.reverse(Coordinate(latitude=-5.089, longitude=-42.802))


asyncio.run(main())
```

Ten calls to the same point; only the first reaches the `NominatimBackend`.
Keys are stable and carry no raw input — a rounded coordinate and a hashed
text:

```
geocoding:reverse:v1:<latitude rounded to 3 places>:<longitude rounded to 3 places>
geocoding:search:v1:<SHA-256 of the normalized text>
```

### Rounding: 3 places is a ~111 m grid

`reverse` rounds the coordinate to 3 places **before** keying **and before**
calling the backend — the exact reading lives only in the process that
received it. The table below is the measured distance between a whole degree
of latitude at −5° and each finer neighbour
([`haversine_km`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/web-ui-utils/geo/#tempest_fastapi_sdk.geo.haversine_km)):

| Places | Cell side |
| --- | --- |
| 0 (whole degree) | 111 km |
| 1 | 11.1 km |
| 2 | 1.11 km |
| 3 | 111 m |
| 4 | 11 m |
| 5 | 1.1 m |

Three places is ~111 m: a city block, the grain at which the same address
resolves to the same building. Two GPS readings ~40 m apart land on the same
key (measured), so a hit needs a third of the places — more places would
fragment the cache without improving the answer. And `-0.0001` and `0.0001`
both land on `0.000`: `-0.0` never splits a key into two entries.

### A backend that answers nothing

A backend that finds no address answers `None` — "there is no place here". By
default that is **not** cached: Nominatim may index the place later, and the
question costs 1 req/s. With `cache_misses=True` the wrapper stores the empty
answer on the key and the second question costs zero — turn it on when the
absence is stable, like an address you are certain does not exist in the
base.

### Store: memory, Redis, yours

`InMemoryGeocodeCacheStore` is the store for tests and dev: a `dict` with the
TTL checked on read — it expires in the process, not in Redis. Production
shares the cache across replicas, in Redis:

```python
import asyncio

import httpx

from tempest_fastapi_sdk.cache import AsyncRedisManager
from tempest_fastapi_sdk.geo import (
    CachedGeocodingBackend,
    Coordinate,
    NominatimBackend,
    RedisGeocodeCacheStore,
)


async def main() -> None:
    """Run this example."""
    manager = AsyncRedisManager("redis://localhost:6379/0")
    await manager.connect()
    try:
        async with httpx.AsyncClient() as client:
            geocoder = NominatimBackend(http_client=client, user_agent="my-app/1.0")
            cached = CachedGeocodingBackend(
                backend=geocoder,
                store=RedisGeocodeCacheStore(manager.client_proxy),
            )
            await cached.reverse(Coordinate(latitude=-5.089, longitude=-42.802))
    finally:
        await manager.disconnect()


asyncio.run(main())
```

The default TTL is 30 days (`DEFAULT_GEOCODE_CACHE_TTL_SECONDS`) and the key
prefix is `geocoding` (`DEFAULT_GEOCODE_CACHE_KEY_PREFIX`) — tune them for
your instance with `ttl_seconds=` and `key_prefix=`. Your own store:
implement
[`GeocodeCacheStore`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/web-ui-utils/geo/#tempest_fastapi_sdk.geo.GeocodeCacheStore)
as a class with `get(key) -> str | None` and `set(key, value, ttl_seconds)`
— that is the whole contract.

A failed cache read or write, a payload that does not parse: everything is
logged on the `tempest_fastapi_sdk.geo.cache` logger and degrades to "ask
again", never to an error for the request. The only exception that bubbles up
is the backend's own — the cache does not hide what the source answered.

### Recap

- `CachedGeocodingBackend(backend=..., store=...)` wraps any
  `GeocodingBackend`; only the first call per key reaches the backend.
- `reverse` rounds the coordinate to 3 places (~111 m, measured) before
  keying and before calling the backend; the `geocode` text enters the key
  via SHA-256, never raw.
- `InMemoryGeocodeCacheStore` for tests and dev; `RedisGeocodeCacheStore` for
  a shared cache; implement `GeocodeCacheStore` for your own.
- `cache_misses=True` starts caching "not found"; a backend failure bubbles
  up without becoming a hit.

## Structured address (`GeocodeAddress`)

`GeocodeResult.display_name` is one string for the screen: saving city and
state into separate columns means parsing it, and address formats are exactly
the kind of thing that varies. Because `NominatimBackend` asks for
`addressdetails=1` on both directions, the result carries
[`GeocodeAddress`](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/reference/web-ui-utils/geo/#tempest_fastapi_sdk.geo.GeocodeAddress)
in `hit.address`, one part per field:

```python
import asyncio

import httpx

from tempest_fastapi_sdk.geo import Coordinate, NominatimBackend


async def main() -> None:
    """Run this example."""
    async with httpx.AsyncClient() as client:
        geocoder = NominatimBackend(http_client=client, user_agent="my-app/1.0")
        hit = await geocoder.reverse(Coordinate(latitude=-5.0892, longitude=-42.8019))
        if hit and hit.address:
            print(hit.address.city)
            print(hit.address.state)
            print(hit.address.state_code)
            print(hit.address.country_code)
            print(hit.address.postcode)


asyncio.run(main())
```

Output — what the server answered for these coordinates (payload recorded on
2026-10-07, Esperança Garcia Memorial, Teresina/PI):

```text
Teresina
Piauí
PI
BR
64001-490
```

All six fields are optional: the server returns only what it knows about the
matched place. `city` is the first of `city`, `town`, `village` and
`municipality` present in the response — that order was measured, not chosen:
one point in São José da Tenda/PI answers with `town` (the municipality),
`village` (the seat) and `hamlet` together, and taking whichever key comes
first would store the village in place of the municipality. `state_code` is
the part after the `-` of `ISO3166-2-lvl4` (`"BR-PI"` → `"PI"`), and
`country_code` comes uppercased (`"br"` → `"BR"`) because the server spells
it lowercase.

`address` is `None` when the response carries no address object — the case
of a backend that does not send one, with no exception and no required field
involved.

## Distance matrix and route geometry

OSRM does more than point-to-point: `matrix` computes N×M in one call
(dispatching, "nearest courier") and `route(..., with_geometry=True)`
returns the route line decoded into `TravelEstimate.geometry`:

```python
import asyncio

import httpx

from tempest_fastapi_sdk.geo import Coordinate, OSRMBackend

store_a = Coordinate(latitude=-8.0476, longitude=-34.8770)
store_b = Coordinate(latitude=-7.9899, longitude=-34.8386)
a, b = store_a, store_b
client = httpx.AsyncClient()
destinations = [
    Coordinate(latitude=-7.9899, longitude=-34.8386),
    Coordinate(latitude=-8.0631, longitude=-34.8711),
    Coordinate(latitude=-8.1127, longitude=-34.9156),
]


def draw_on_map(line: list[Coordinate]) -> None:
    """Render the route line on your map widget."""


origin = Coordinate(latitude=-8.0476, longitude=-34.8770)
origins = [origin]
backend = OSRMBackend(http_client=client)


async def main() -> None:
    """Run this example."""
    matrix = await backend.matrix(origins, destinations)  # DistanceMatrix
    print(matrix.durations_minutes[0][2])  # time origin 0 -> destination 2

    route = await backend.route(a, b, with_geometry=True)
    draw_on_map(route.geometry)  # list[Coordinate]


asyncio.run(main())
```

`encode_polyline` / `decode_polyline` convert the line to/from the compact
Google/OSRM format (precision 5 or 6), no dependency.

## Route through stops (`route_through`)

`route` draws origin → destination. A trip with stops (A → B → C) — a bus
line, a delivery with several pickups — comes out of one call with
`route_through`: OSRM gets every point and answers the total **and** one
stretch (`legs`) per consecutive pair, with the distance and time of each.

```python
import asyncio

import httpx

from tempest_fastapi_sdk.geo import (
    Coordinate,
    OSRMBackend,
    RouteThroughResult,
    TravelModeEnum,
    estimate_route_through,
)

PARADAS: list[Coordinate] = [
    Coordinate(latitude=-5.0892, longitude=-42.8019),
    Coordinate(latitude=-5.0381, longitude=-42.4608),
    Coordinate(latitude=-4.8278, longitude=-42.1686),
]


async def rota_com_paradas(client: httpx.AsyncClient) -> RouteThroughResult:
    """Traça a rota pelas paradas no OSRM e cai na estimativa offline."""
    backend = OSRMBackend(http_client=client)
    try:
        return await backend.route_through(PARADAS, mode=TravelModeEnum.BUS)
    except RuntimeError:
        return estimate_route_through(PARADAS, TravelModeEnum.BUS)


def osrm_fake(request: httpx.Request) -> httpx.Response:
    """Responde como o OSRM: dois trechos e o total."""
    legs = [
        {"distance": 41_250.0, "duration": 2_100.0},
        {"distance": 39_800.0, "duration": 1_980.0},
    ]
    route = {"distance": 81_050.0, "duration": 4_080.0, "legs": legs}
    return httpx.Response(200, json={"code": "Ok", "routes": [route]})


def osrm_fora_do_ar(request: httpx.Request) -> httpx.Response:
    """Simula o servidor indisponível."""
    return httpx.Response(503)


async def main() -> None:
    """Roda a mesma função com o OSRM respondendo e fora do ar."""
    for handler in (osrm_fake, osrm_fora_do_ar):
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            rota = await rota_com_paradas(client)
        trechos = [f"{leg.distance_km:.1f} km" for leg in rota.legs]
        print(rota.source, f"{rota.distance_km:.1f} km", f"{rota.duration_minutes:.0f} min", trechos)


asyncio.run(main())
```

Measured output (the first case is a **fake** OSRM server built with
`httpx.MockTransport`, so the example runs offline; the second is the same
client getting a `503`):

```text
osrm 81.0 km 109 min ['41.2 km', '39.8 km']
heuristic 101.6 km 195 min ['49.7 km', '51.9 km']
```

What happens there:

- **One `RouteThroughResult`**: `distance_km`, `duration_minutes`, `source`,
  `geometry` and `legs: list[TravelEstimate]`. `legs[i]` goes from
  `PARADAS[i]` to `PARADAS[i + 1]`, so N points give N − 1 legs, and the legs
  add up to the total.
- **The mode factor applies everywhere.** With `TravelModeEnum.BUS`, the
  total and every leg get the car duration × 1.6, exactly like `route`
  (68 car minutes became 109 minutes in the example).
- **`with_geometry=True`** decodes the whole route line into `geometry`. The
  legs carry no geometry.
- **The offline fallback** is `estimate_route_through`: it sums
  `estimate_travel` per leg, with `source="heuristic"` and, with
  `with_geometry=True`, a straight-line geometry (the points themselves).

!!! info "Point limit"
    The public demo answered `"Ok"` with 500 coordinates and
    `{"code": "TooBig", "message": "Number of entries 501 is higher than
    current maximum (500)"}` with 501 (measured on 2026-11-18). That is why
    `DEFAULT_OSRM_MAX_POINTS` is `500`, and above it `route_through` raises
    `ValueError` **before** any request leaves. Your own server with another
    `--max-viaroute-size`? Pass `OSRMBackend(..., max_points=N)`.

`route_through` and `matrix` are part of the `RoutingBackend` Protocol as of
the same release, and `FakeRoutingBackend` implements both — a backend of
your own needs all three methods to keep passing the `isinstance` check.

## Geometry: projection, geofence, length

```python
from tempest_fastapi_sdk.geo import (
    Coordinate,
    bounding_box,
    destination_point,
    initial_bearing,
    path_length_km,
    point_in_polygon,
    polygon_area_km2,
)

point = Coordinate(latitude=-8.0476, longitude=-34.8770)
center = point
delivery_zone = bounding_box(point, radius_km=5)
zone_polygon = [
    Coordinate(latitude=delivery_zone.min_latitude, longitude=delivery_zone.min_longitude),
    Coordinate(latitude=delivery_zone.min_latitude, longitude=delivery_zone.max_longitude),
    Coordinate(latitude=delivery_zone.max_latitude, longitude=delivery_zone.max_longitude),
    Coordinate(latitude=delivery_zone.max_latitude, longitude=delivery_zone.min_longitude),
]
gps_points = [point, Coordinate(latitude=-7.9899, longitude=-34.8386)]

target = destination_point(center, bearing_degrees=90.0, distance_km=2.0)  # 2 km east
heading = initial_bearing(center, target)  # ~90.0
inside = delivery_zone.contains(point)  # geofence: the cheap box test
in_polygon = point_in_polygon(point, zone_polygon)  # geofence: the ring
area = polygon_area_km2(zone_polygon)
travelled = path_length_km(gps_points)
```

## Spatial grid (Grid Tiling)

Use `generate_grid`, `cell_for`, `neighbor_cells` and `round_to_grid` to partition a `BoundingBox` into deterministic `Decimal` cells (zero binary float drift, zero external dependencies) — handy for tile sweeps, spatial caching and `set`/`dict` deduplication:

```python
from tempest_fastapi_sdk.geo import (
    DEFAULT_GRID_DECIMAL_PLACES, BoundingBox, Coordinate, GridCellSchema,
    cell_for, generate_grid, neighbor_cells, round_to_grid,
)

coord = Coordinate(latitude=-23.5505, longitude=-46.6333)
cell: GridCellSchema = cell_for(coord)
bbox = BoundingBox(min_latitude=-23.56, max_latitude=-23.54, min_longitude=-46.65, max_longitude=-46.63)
grid: list[GridCellSchema] = generate_grid(bbox, decimal_places=DEFAULT_GRID_DECIMAL_PLACES)
neighbors: list[GridCellSchema] = neighbor_cells(cell)
print(round_to_grid(-23.555))
print(cell, cell.to_coordinate())
print(len(grid), len(neighbors), len(set(grid) | set(neighbors)))
```

Measured output:

```text
-23.56
latitude=Decimal('-23.55') longitude=Decimal('-46.63') latitude=-23.55 longitude=-46.63
9 9 12
```

- `DEFAULT_GRID_DECIMAL_PLACES = 2` (~1.11 km per step); `round_to_grid` uses `ROUND_HALF_UP` and normalizes `-0.00` to `0.00`.
- `GridCellSchema` is immutable (`frozen=True`), hashable and converts to `Coordinate` via `.to_coordinate()`.
- `generate_grid` sweeps southwest → northeast and rejects inverted `bbox` or `decimal_places < 0` with `ValueError`; `neighbor_cells` returns the 3×3 neighborhood omitting offsets outside `[-90, 90]` / `[-180, 180]`.

## Brazil: UF centroid, CEP and address → coordinate

```python
import asyncio

import httpx

from tempest_fastapi_sdk.geo import NominatimBackend, cep_to_coordinate, uf_centroid

geocoder = NominatimBackend(http_client=httpx.AsyncClient())
pin = uf_centroid("SP")  # approximate state centre, offline


async def main() -> None:
    """Run this example."""
    coord = await cep_to_coordinate("01310-100", geocoder=geocoder)  # via Nominatim


asyncio.run(main())
```

### Free-text address: `resolve_br_coordinate`

Brazilian sign-up data often keeps the address in a single field, with the
CEP somewhere in the middle (`"Av. Paulista, 1578 - 01310-200"`).
`resolve_br_coordinate` tries three sources, most precise first, and returns
the first that answers:

1. the **CEP** found in `address` or `complement` (`extract_cep`), through
   `cep_to_coordinate`;
2. the **full address** — `"address, city, UFEnum, Brasil"`, empty parts left
   out — geocoded;
3. the **state centroid** (`uf_centroid`), offline.

```python
import asyncio

from tempest_fastapi_sdk.geo import extract_cep, resolve_br_coordinate

print(extract_cep("Av. Frei Serafim, 2280", "CEP 64001020, sala 4"))


async def main() -> None:
    """Run this example."""
    point = await resolve_br_coordinate(
        geocoder=None,
        uf="pi",
        address="Av. Frei Serafim, 2280",
        city="Teresina",
    )
    print(point)
    print(await resolve_br_coordinate(geocoder=None, uf="ZZ"))


asyncio.run(main())
```

Output:

```text
64001-020
latitude=-7.4 longitude=-42.5
None
```

- `geocoder=None` skips straight to the centroid — the offline path, for tests
  and for deployments without geocoding. An unknown UF returns `None`.
- **A geocoder failure never propagates.** Any exception from `geocode` is
  logged at `WARNING` (with the traceback) and the chain moves to the next
  step; the worst outcome is the state centroid.
- **Retrying belongs to the geocoder you inject.** The function only sees the
  failure after its attempts are spent. Wrap the backend in `RetryingGeocoder`:

```python
import httpx

from tempest_fastapi_sdk.geo import NominatimBackend, RetryingGeocoder
from tempest_fastapi_sdk.utils import RetryPolicy

geocoder: RetryingGeocoder = RetryingGeocoder(
    NominatimBackend(
        http_client=httpx.AsyncClient(timeout=10.0),
        user_agent="my-service/1.0 (ops@example.com)",
    ),
    policy=RetryPolicy(max_attempts=3),
)
```

`RetryingGeocoder` works for any `GeocodingBackend`, both ways:

| What happened | What it does |
| --- | --- |
| Transport error (refused connection, timeout) | tries again |
| Status `429`, `500`, `502`, `503` or `504` | tries again, waiting for the `Retry-After` when it is longer than the backoff |
| `Retry-After` above `max_retry_after_seconds` (60 s by default) | stops and raises the error |
| Any other `4xx` | raises the error on the first attempt |
| `None` (address not found) | returns `None`, with no retry |

The list of statuses comes from `RetryPolicy(retry_statuses=...)`. Once the
attempts are spent, the backend's last error is raised unchanged.

!!! warning "If you copied the class this page used to teach"
    Up to 1.9.0, this recipe told you to write a `RetryingGeocoder` with
    `@async_retry(..., (httpx.HTTPError,))`. With `NominatimBackend` it never
    retried: the backend raises `RuntimeError`, and the decorator only looks at
    the exception's type. Replace the class with the import above.

!!! warning "Keep public Nominatim off the request path"
    The public instance limits you to ~1 req/s and requires your own
    `User-Agent`. Resolve the coordinate in the background (after saving the
    record), not in the user's request.

## A user's city and state (`BRLocationMixin`) *(v0.367.0+)*

To know **where** in Brazil your users (or stores, or orders) are, mix
`BRLocationMixin` into the model. It adds three columns, all nullable (an
existing table gains them with a plain migration):

| Column | Type | What it holds |
| --- | --- | --- |
| `city` | `String(64)` | the official IBGE name (`"São Paulo"`) |
| `state` | `String(2)`, indexed | the state's acronym (`"SP"`) |
| `city_ibge_code` | `Integer`, indexed | the seven-digit IBGE code (`3550308`) |

Always write through `set_br_location(city, state)`: it looks the city up in
the 5571 municipalities the SDK already ships, with no network, accepts any
case and accents, and stores the official spelling and the code. A city the
state does not have raises `UnknownMunicipalityError`, and the row is left
as it was.

```python
import asyncio

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.geo import (
    BRLocationMixin,
    BRLocationSchema,
    Coordinate,
    UnknownMunicipalityError,
    br_location_distribution,
    render_br_map_svg,
    uf_at,
)


class UserModel(BRLocationMixin, BaseUserModel):
    """Users with the city and state they live in."""

    __tablename__ = "users"


async def main() -> None:
    """Store three users, refuse a wrong city and count per state and city."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(UserModel.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        await store(session)
        result = await br_location_distribution(session, UserModel)
    print(result.total, result.located, result.unlocated)
    print(result.state_counts())
    print([(city.city, city.state, city.count) for city in result.cities])
    print(BRLocationSchema(city="belo horizonte", state="MG"))
    print(uf_at(Coordinate(latitude=-15.79, longitude=-47.88)))
    print(render_br_map_svg(result.state_counts())[:60])
    await engine.dispose()


async def store(session: AsyncSession) -> None:
    """Add the users; the last one has no location yet."""
    for email, city, state in [
        ("ana@example.com", "sao paulo", "SP"),
        ("bia@example.com", "SÃO PAULO", "sp"),
        ("caio@example.com", "Recife", "PE"),
    ]:
        user = UserModel(email=email, hashed_password="")
        user.set_br_location(city, state)
        session.add(user)
    try:
        UserModel(email="x@example.com", hashed_password="").set_br_location(
            "Recife", "SP"
        )
    except UnknownMunicipalityError as error:
        print(error)
    session.add(UserModel(email="dani@example.com", hashed_password=""))
    await session.commit()


asyncio.run(main())
```

Measured output:

```text
SP has no municipality named 'Recife'
4 3 1
{'SP': 2, 'PE': 1}
[('São Paulo', 'SP', 2), ('Recife', 'PE', 1)]
city='Belo Horizonte' state='MG' city_ibge_code=3106200
DF
<svg class="tempest-br-map" viewBox="0 0 1000 969" role="img
```

Piece by piece:

- `set_br_location("sao paulo", "SP")` and `set_br_location("SÃO PAULO", "sp")`
  store the same `"São Paulo"`, so the count does not split by spelling.
- `BRLocationSchema` runs the same check at the API edge: in a FastAPI route,
  a city the state does not have answers `422` before the handler, and a
  valid one comes back with the official name and `city_ibge_code`.
- `br_location_distribution(session, Model)` counts in three aggregate
  queries (total, `GROUP BY state`, `GROUP BY city_ibge_code`), without
  loading the rows. `where=` filters all of them and `city_limit=` drops the
  smallest cities.
- `uf_at(coordinate)` answers which state a point falls in, through the
  state outlines the SDK also ships (the IBGE mesh at its lowest quality,
  about 5 000 points for the country).
- `render_br_map_svg(counts, points)` draws Brazil with each state in a
  shade and one bubble per city — what the admin page uses (see
  [Distribution map](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/admin/dashboard.md#geographic-distribution-map-location_maps-v03670)).

!!! note "The outlines are simplified"
    On the IBGE's lowest-quality mesh, 52 of the 5571 municipalities (0.93%)
    fall outside their own state's outline: towns on the coast or on a
    border. All 27 capitals fall inside. That does not matter for the map,
    since the bubble uses the municipality's coordinate; to decide the state
    of an address on a border, do not use `uf_at`.

!!! tip "The shade scale is logarithmic"
    With one state dominating, a linear scale flattens the map: in the
    browser validation (184 users in SP, the others between 1 and 40), 22 of
    the 25 states with users sat in the lightest shade, the 1–36 band.
    Shade `n` goes up to `peak ** (n / 5)`; the legend (`br_map_legend`)
    shows the ranges.

## Recap

- `haversine_km(a, b)` — great-circle distance, pure, always available.
- `bounding_box` / `within_radius` / `nearest` — offline proximity; `key=` for your own objects.
- `GeoPointMixin` + `GeoRepositoryMixin.nearby` — radius search in the DB (PostGIS via `PostGISRepositoryMixin`, without `extra_filters` or `paginate_nearby`).
- `GeoRepositoryMixin.paginate_nearby` — radius, sort, `COUNT` and page in SQL, no PostGIS; each item is `NearbyMatch(row, distance_km)`.
- `NominatimBackend` — address<->coordinate geocoding with `bounding_box`, `country_codes` and `feature_type`, free, injected `httpx`.
- `GridCellSchema` / `round_to_grid` / `cell_for` / `generate_grid` / `neighbor_cells` — pure `Decimal` spatial grid tiling (`DEFAULT_GRID_DECIMAL_PLACES = 2`), no float drift.
- `OSRMBackend.matrix` / `route(with_geometry=True)` — N×M matrix and route line; `encode_polyline`/`decode_polyline`.
- `OSRMBackend.route_through` / `estimate_route_through` — route through stops in one call, one `leg` per stretch, offline fallback and point cap (`DEFAULT_OSRM_MAX_POINTS`).
- `destination_point` / `initial_bearing` / `point_in_polygon` / `polygon_area_km2` / `path_length_km` — offline geometry.
- `uf_centroid` / `cep_to_coordinate` — Brazil shortcuts.
- `BRLocationMixin` / `BRLocationSchema` / `br_location_distribution` — city and state checked against the IBGE and the count per state and city; `render_br_map_svg` / `uf_at` — the offline map of Brazil.
- `extract_cep` / `resolve_br_coordinate` — CEP from free text and the CEP → address → state centroid chain, never raising on a geocoder failure.
- `estimate_travel` / `OSRMBackend.route` — distance + time (`heuristic`/`osrm`); car/motorcycle/bus/bicycle/pedestrian modes.
