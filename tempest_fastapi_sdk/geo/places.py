"""Points of interest (POIs) via the Overpass API and the ``PlacesBackend`` seam.

Provides a provider-agnostic :class:`PlaceSchema` and the
:class:`PlacesBackend` protocol so services can swap between OpenStreetMap's
Overpass API (:class:`OverpassPlacesBackend`), commercial places APIs and
:class:`~tempest_fastapi_sdk.testing.fakes.FakePlacesBackend` without touching
domain logic.

:func:`parse_overpass_places` is a pure function with zero I/O that turns a
decoded ``[out:json]`` Overpass payload into :class:`PlaceSchema` instances.
:class:`OverpassPlacesBackend` builds validated Overpass QL queries (radius
``around:``, rectangular ``bbox``, and single-element tag lookups), enforces an
explicit identifying ``User-Agent`` header (public Overpass rejects generic
client agents with HTTP 406), and retries transient ``429`` / ``502`` / ``503``
/ ``504`` responses with bounded exponential backoff via :class:`RetryPolicy`.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections.abc import Mapping, Sequence
from typing import Final, Protocol, runtime_checkable

import httpx
from pydantic import Field, JsonValue

from tempest_fastapi_sdk.geo.schemas import BoundingBox, Coordinate
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.utils.http_client import HTTPClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy

DEFAULT_OVERPASS_URL: Final[str] = "https://overpass-api.de/api/interpreter"
"""Public OpenStreetMap Overpass API interpreter endpoint."""

DEFAULT_OVERPASS_AMENITY_TYPES: Final[tuple[str, ...]] = (
    "restaurant",
    "cafe",
    "bar",
    "pub",
    "fast_food",
    "ice_cream",
    "pharmacy",
    "clinic",
    "hospital",
    "dentist",
    "doctors",
    "veterinary",
    "bank",
    "fuel",
    "school",
    "library",
    "cinema",
    "theatre",
    "post_office",
    "marketplace",
)
"""Default OSM ``amenity`` values queried alongside ``shop`` elements."""

DEFAULT_OVERPASS_RETRY_STATUSES: Final[frozenset[int]] = frozenset({429, 502, 503, 504})
"""HTTP status codes retried by default against an Overpass server."""

_GENERIC_USER_AGENT_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "aiohttp",
        "curl",
        "httpx",
        "python-httpx",
        "python-requests",
        "python-urllib",
        "urllib",
        "wget",
    }
)
_AMENITY_TYPE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9_]+$")
_VALID_OSM_TYPES: Final[frozenset[str]] = frozenset({"node", "way", "relation"})
_HTTP_TIMEOUT_MARGIN_SECONDS: Final[float] = 15.0


class PlaceSchema(BaseSchema):
    """Normalized point of interest shared across places backends.

    Optional fields default to ``None`` (or empty collections) so OpenStreetMap
    Overpass, Google Places and scraper adapters can populate only the fields
    each source provides while exposing one contract to callers.

    Attributes:
        source: Provider identifier (for example ``"overpass"``).
        external_id: Provider-scoped identifier (for Overpass,
            ``"<type>/<id>"`` such as ``"node/12345"`` or ``"way/67890"``).
        name: Human-readable place name.
        coordinate: Geographic coordinate of the place (WGS84), when supplied
            by the provider (may be ``None`` on partial detail lookups whose
            field mask omits coordinates).
        address: Formatted street address assembled from provider fields, when
            available.
        categories: Provider category labels (for Overpass, ``shop`` and
            ``amenity`` tag values).
        phone: Contact phone number, when available.
        website_uri: Public website URL, when available.
        rating: Aggregate user rating, when the provider supplies one.
        neighborhood: Suburb or neighborhood name, when available.
        city: City or municipality name, when available.
        state: State or region name, when available.
        postal_code: Postal code, when available.
        raw_data: Raw provider payload preserved for downstream inspection or
            enrichment.
    """

    source: str = Field(
        title="Source",
        description="Identifier of the places backend that returned this record.",
        examples=["overpass"],
    )
    external_id: str = Field(
        title="External ID",
        description="Provider-specific unique identifier for the place.",
        examples=["node/123456789"],
    )
    name: str = Field(
        title="Name",
        description="Human-readable name of the place.",
        examples=["Padaria Central"],
    )
    coordinate: Coordinate | None = Field(
        default=None,
        title="Coordinate",
        description=(
            "Geographic location of the place in WGS84 decimal degrees, when "
            "supplied by the provider."
        ),
    )
    address: str | None = Field(
        default=None,
        title="Address",
        description="Formatted address assembled from available address parts.",
        examples=["Av. Paulista, 1000, Bela Vista, São Paulo - SP, 01310-100"],
    )
    categories: list[str] = Field(
        default_factory=list,
        title="Categories",
        description="Category tags reported by the provider.",
        examples=[["bakery", "cafe"]],
    )
    phone: str | None = Field(
        default=None,
        title="Phone",
        description="Contact phone number, when reported.",
        examples=["+55 11 3000-0000"],
    )
    website_uri: str | None = Field(
        default=None,
        title="Website URI",
        description="Public website URL, when reported.",
        examples=["https://padariacentral.example.com"],
    )
    rating: float | None = Field(
        default=None,
        title="Rating",
        description="Aggregate rating reported by the provider, when available.",
        examples=[4.7],
    )
    neighborhood: str | None = Field(
        default=None,
        title="Neighborhood",
        description="Suburb or neighborhood name, when reported.",
        examples=["Bela Vista"],
    )
    city: str | None = Field(
        default=None,
        title="City",
        description="City or municipality name, when reported.",
        examples=["São Paulo"],
    )
    state: str | None = Field(
        default=None,
        title="State",
        description="State or province name, when reported.",
        examples=["SP"],
    )
    postal_code: str | None = Field(
        default=None,
        title="Postal code",
        description="Postal code, when reported.",
        examples=["01310-100"],
    )
    raw_data: dict[str, JsonValue] = Field(
        default_factory=dict,
        title="Raw data",
        description="Original provider payload kept for inspection or enrichment.",
    )


@runtime_checkable
class PlacesBackend(Protocol):
    """Protocol for searching points of interest around a coordinate.

    :class:`OverpassPlacesBackend` implements this seam against an Overpass API
    server, and :class:`~tempest_fastapi_sdk.testing.fakes.FakePlacesBackend`
    implements it in memory for offline tests.
    """

    async def search_nearby(
        self,
        coordinate: Coordinate,
        *,
        radius_m: int = 800,
    ) -> list[PlaceSchema]:
        """Find points of interest within ``radius_m`` meters of ``coordinate``.

        Args:
            coordinate (Coordinate): Center point of the search.
            radius_m (int): Search radius in meters. Defaults to ``800``.

        Returns:
            list[PlaceSchema]: Matching places. Empty when nothing matches.
        """
        ...


@runtime_checkable
class BoundingBoxPlacesBackend(PlacesBackend, Protocol):
    """A :class:`PlacesBackend` that also supports bounding-box queries."""

    async def search_bbox(
        self,
        bbox: BoundingBox,
    ) -> list[PlaceSchema]:
        """Find points of interest inside an axis-aligned bounding box.

        Args:
            bbox (BoundingBox): Geographic rectangle to query.

        Returns:
            list[PlaceSchema]: Matching places inside ``bbox``. Empty when
            nothing matches.
        """
        ...


def _clean_str(value: JsonValue) -> str | None:
    """Return a stripped non-empty string for scalar JSON values, else ``None``.

    Args:
        value (JsonValue): Candidate value read from a JSON mapping.

    Returns:
        str | None: Trimmed string when ``value`` is a non-empty string,
        otherwise ``None``.
    """
    if not isinstance(value, str):
        return None
    cleaned: str = value.strip()
    return cleaned or None


def _coerce_finite_float(value: JsonValue) -> float | None:
    """Convert a JSON number (excluding booleans) into a finite ``float``.

    Args:
        value (JsonValue): Candidate coordinate component.

    Returns:
        float | None: Finite float value, or ``None`` when not a valid number.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    numeric: float = float(value)
    return numeric if math.isfinite(numeric) else None


def _extract_coordinate(element: Mapping[str, JsonValue]) -> Coordinate | None:
    """Extract a WGS84 :class:`Coordinate` from a node or ``out center`` element.

    Nodes carry ``lat`` and ``lon`` at the top level, while ``way`` and
    ``relation`` elements returned with ``out center;`` carry them inside a
    nested ``center`` object.

    Args:
        element (Mapping[str, JsonValue]): Raw Overpass element dictionary.

    Returns:
        Coordinate | None: Validated coordinate, or ``None`` when coordinates
        are absent or out of WGS84 bounds.
    """
    raw_lat: JsonValue = element.get("lat")
    raw_lon: JsonValue = element.get("lon")
    if raw_lat is None or raw_lon is None:
        center: JsonValue = element.get("center")
        if isinstance(center, Mapping):
            raw_lat = center.get("lat")
            raw_lon = center.get("lon")
    lat: float | None = _coerce_finite_float(raw_lat)
    lon: float | None = _coerce_finite_float(raw_lon)
    if lat is None or lon is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return Coordinate(latitude=lat, longitude=lon)


def _assemble_address(
    *,
    street: str | None,
    housenumber: str | None,
    neighborhood: str | None,
    city: str | None,
    state: str | None,
    postal_code: str | None,
    full_address: str | None,
) -> str | None:
    """Build a human-readable address line from OSM ``addr:*`` components.

    Args:
        street (str | None): ``addr:street`` value.
        housenumber (str | None): ``addr:housenumber`` value.
        neighborhood (str | None): ``addr:suburb`` or ``addr:neighbourhood``.
        city (str | None): ``addr:city`` value.
        state (str | None): ``addr:state`` value.
        postal_code (str | None): ``addr:postcode`` value.
        full_address (str | None): ``addr:full`` fallback when structured parts
            are absent.

    Returns:
        str | None: Formatted address string, or ``None`` when no address tags
        are present.
    """
    street_line: str | None
    if street and housenumber:
        street_line = f"{street}, {housenumber}"
    elif street:
        street_line = street
    else:
        street_line = None

    city_state: str | None
    if city and state:
        city_state = f"{city} - {state}"
    elif city:
        city_state = city
    elif state:
        city_state = state
    else:
        city_state = None

    parts: list[str] = [
        part
        for part in (street_line, neighborhood, city_state, postal_code)
        if part is not None
    ]
    if parts:
        return ", ".join(parts)
    return full_address


def _extract_categories(tags: Mapping[str, JsonValue]) -> list[str]:
    """Extract deduplicated category labels from ``shop`` and ``amenity`` tags.

    Multi-value OSM tags separated by ``;`` are split into individual entries
    while preserving order.

    Args:
        tags (Mapping[str, JsonValue]): Raw OSM tag mapping for an element.

    Returns:
        list[str]: Ordered, unique category values.
    """
    categories: list[str] = []
    seen: set[str] = set()
    for key in ("shop", "amenity"):
        raw: str | None = _clean_str(tags.get(key))
        if raw is None:
            continue
        for token in raw.split(";"):
            label: str = token.strip()
            if label and label not in seen:
                seen.add(label)
                categories.append(label)
    return categories


def _validate_user_agent(user_agent: str) -> str:
    """Validate an explicit, non-generic ``User-Agent`` header value.

    Public Overpass instances reject requests with empty or generic HTTP client
    agents (such as ``python-httpx`` or ``curl``) with HTTP 406.

    Args:
        user_agent (str): Application identifier to send as ``User-Agent``.

    Returns:
        str: Trimmed ``User-Agent`` string.

    Raises:
        ValueError: When ``user_agent`` is blank or starts with a generic HTTP
            client token.
    """
    cleaned: str = user_agent.strip()
    if not cleaned:
        raise ValueError("user_agent must be a non-empty identifying string")
    first_token: str = cleaned.lower().split("/", 1)[0].split(" ", 1)[0]
    if first_token in _GENERIC_USER_AGENT_TOKENS:
        raise ValueError(
            "user_agent must identify your application; generic client names "
            f"such as {first_token!r} are rejected by public Overpass with HTTP 406"
        )
    return cleaned


def _validate_amenity_types(amenity_types: Sequence[str]) -> tuple[str, ...]:
    """Validate and deduplicate OSM ``amenity`` names for safe QL interpolation.

    Args:
        amenity_types (Sequence[str]): Amenity tag values to include in the
            Overpass regex filter.

    Returns:
        tuple[str, ...]: Validated, deduplicated amenity values in original order.

    Raises:
        ValueError: When any value contains characters outside ``^[a-z0-9_]+$``.
    """
    validated: list[str] = []
    seen: set[str] = set()
    for raw in amenity_types:
        if not isinstance(raw, str) or not _AMENITY_TYPE_PATTERN.fullmatch(raw):
            raise ValueError(
                f"invalid Overpass amenity type {raw!r}; expected lowercase "
                "alphanumeric/underscore identifier matching ^[a-z0-9_]+$"
            )
        if raw not in seen:
            seen.add(raw)
            validated.append(raw)
    return tuple(validated)


def _parse_osm_id(osm_id: str) -> tuple[str, str]:
    """Validate and split a canonical ``"<type>/<id>"`` OpenStreetMap identifier.

    Args:
        osm_id (str): Identifier such as ``"node/123"``, ``"way/456"`` or
            ``"relation/789"``.

    Returns:
        tuple[str, str]: ``(osm_type, osm_number)`` pair safe for Overpass QL.

    Raises:
        ValueError: When ``osm_id`` does not match ``node|way|relation/<positive-int>``.
    """
    parts: list[str] = osm_id.split("/")
    if len(parts) != 2:
        raise ValueError(
            f"osm_id must be '<type>/<id>' (node, way or relation), got {osm_id!r}"
        )
    osm_type, osm_number = parts
    if (
        osm_type not in _VALID_OSM_TYPES
        or not osm_number
        or not osm_number.isascii()
        or not osm_number.isdigit()
        or int(osm_number) <= 0
    ):
        raise ValueError(
            "osm_id must be '<type>/<positive-int>' (node, way or relation), "
            f"got {osm_id!r}"
        )
    return osm_type, osm_number


def _default_overpass_retry_policy() -> RetryPolicy:
    """Build the default Overpass retry policy for ``429`` and ``502``-``504``.

    Returns:
        RetryPolicy: Three attempts with bounded exponential backoff on
        :data:`DEFAULT_OVERPASS_RETRY_STATUSES`.
    """
    return RetryPolicy(
        max_attempts=3,
        backoff_initial_seconds=1.0,
        backoff_max_seconds=8.0,
        retry_statuses=DEFAULT_OVERPASS_RETRY_STATUSES,
    )


def parse_overpass_places(payload: Mapping[str, JsonValue]) -> list[PlaceSchema]:
    """Parse an Overpass API ``[out:json]`` payload into :class:`PlaceSchema` items.

    Elements without a non-empty ``tags.name`` or without a valid WGS84
    coordinate (top-level ``lat``/``lon`` for nodes, or ``center.lat``/``lon``
    for ways and relations queried with ``out center;``) are silently
    discarded.

    Args:
        payload (Mapping[str, JsonValue]): Decoded JSON body returned by the
            Overpass API interpreter (``{"elements": [...]}``).

    Returns:
        list[PlaceSchema]: Normalized places with ``source="overpass"`` and
        ``external_id="<type>/<id>"``.
    """
    elements: JsonValue = payload.get("elements")
    if not isinstance(elements, list):
        return []

    places: list[PlaceSchema] = []
    for element in elements:
        if not isinstance(element, Mapping):
            continue
        elem_type: str | None = _clean_str(element.get("type"))
        raw_id: JsonValue = element.get("id")
        if elem_type is None or isinstance(raw_id, bool):
            continue
        if isinstance(raw_id, int):
            elem_id = str(raw_id)
        elif isinstance(raw_id, str) and raw_id.strip():
            elem_id = raw_id.strip()
        else:
            continue

        raw_tags: JsonValue = element.get("tags")
        if not isinstance(raw_tags, Mapping):
            continue
        name: str | None = _clean_str(raw_tags.get("name"))
        if name is None:
            continue

        coordinate: Coordinate | None = _extract_coordinate(element)
        if coordinate is None:
            continue

        street: str | None = _clean_str(raw_tags.get("addr:street"))
        housenumber: str | None = _clean_str(raw_tags.get("addr:housenumber"))
        neighborhood: str | None = _clean_str(
            raw_tags.get("addr:suburb")
        ) or _clean_str(raw_tags.get("addr:neighbourhood"))
        city: str | None = _clean_str(raw_tags.get("addr:city"))
        state: str | None = _clean_str(raw_tags.get("addr:state"))
        postal_code: str | None = _clean_str(raw_tags.get("addr:postcode"))
        full_address: str | None = _clean_str(raw_tags.get("addr:full"))
        address: str | None = _assemble_address(
            street=street,
            housenumber=housenumber,
            neighborhood=neighborhood,
            city=city,
            state=state,
            postal_code=postal_code,
            full_address=full_address,
        )
        phone: str | None = _clean_str(raw_tags.get("phone")) or _clean_str(
            raw_tags.get("contact:phone")
        )
        website_uri: str | None = _clean_str(raw_tags.get("website")) or _clean_str(
            raw_tags.get("contact:website")
        )

        places.append(
            PlaceSchema(
                source="overpass",
                external_id=f"{elem_type}/{elem_id}",
                name=name,
                coordinate=coordinate,
                address=address,
                categories=_extract_categories(raw_tags),
                phone=phone,
                website_uri=website_uri,
                rating=None,
                neighborhood=neighborhood,
                city=city,
                state=state,
                postal_code=postal_code,
                raw_data=dict(element),
            )
        )
    return places


class OverpassPlacesBackend:
    """Async Overpass API client implementing :class:`PlacesBackend`.

    Queries OpenStreetMap points of interest (named ``shop`` and configured
    ``amenity`` nodes and ways) by radius (:meth:`search_nearby`), by
    rectangular bounding box (:meth:`search_bbox`), or fetches full OSM tags
    for a single element (:meth:`fetch_tags`).

    When ``client`` is omitted, the backend creates and owns an
    :class:`httpx.AsyncClient` — use ``async with backend:`` or call
    :meth:`aclose` when finished. When ``client`` is supplied by the caller
    (either :class:`~tempest_fastapi_sdk.utils.HTTPClient` or
    :class:`httpx.AsyncClient`), ownership stays with the caller and
    :meth:`aclose` is a no-op.

    Attributes:
        base_url (str): Overpass interpreter URL.
        user_agent (str): Identifying ``User-Agent`` header sent on every call.
        amenity_types (tuple[str, ...]): Validated OSM ``amenity`` tag values
            queried alongside ``shop`` elements.
        retry_policy (RetryPolicy): Backoff and status policy used when running
            over an :class:`httpx.AsyncClient`.
    """

    def __init__(
        self,
        *,
        user_agent: str,
        base_url: str = DEFAULT_OVERPASS_URL,
        client: HTTPClient | httpx.AsyncClient | None = None,
        amenity_types: Sequence[str] = DEFAULT_OVERPASS_AMENITY_TYPES,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        """Initialize the Overpass places client.

        Args:
            user_agent (str): Mandatory identifying ``User-Agent`` header
                (for example ``"myapp/1.0 (https://myapp.example.com)"``).
                Blank strings and generic HTTP client tokens (``python-httpx``,
                ``curl``, ``wget``, ...) raise ``ValueError`` because public
                Overpass rejects them with HTTP 406.
            base_url (str): Overpass API interpreter URL. Defaults to
                :data:`DEFAULT_OVERPASS_URL`.
            client (HTTPClient | httpx.AsyncClient | None): Optional pre-built
                client owned by the caller. When ``None``, the backend creates
                and owns an :class:`httpx.AsyncClient`. When an
                :class:`~tempest_fastapi_sdk.utils.HTTPClient` is passed, retries and
                circuit breaking are handled by that client.
            amenity_types (Sequence[str]): OSM ``amenity`` tag values to query
                alongside ``shop`` elements. Every item must match
                ``^[a-z0-9_]+$`` to prevent Overpass QL injection. Pass an empty
                sequence to query only ``shop`` elements.
            retry_policy (RetryPolicy | None): Retry policy applied when using
                an :class:`httpx.AsyncClient` (injected or owned). Defaults to
                3 attempts with exponential backoff on ``{429, 502, 503, 504}``.

        Raises:
            ValueError: When ``user_agent`` is empty or generic, ``base_url``
                is blank, any ``amenity_types`` entry is invalid, or
                ``retry_policy.max_attempts < 1``.
        """
        self.user_agent: str = _validate_user_agent(user_agent)
        cleaned_url: str = base_url.strip()
        if not cleaned_url:
            raise ValueError("base_url must be a non-empty URL")
        self.base_url: str = cleaned_url
        self.amenity_types: tuple[str, ...] = _validate_amenity_types(amenity_types)
        resolved_policy: RetryPolicy = (
            retry_policy
            if retry_policy is not None
            else _default_overpass_retry_policy()
        )
        if resolved_policy.max_attempts < 1:
            raise ValueError("retry_policy.max_attempts must be >= 1")
        self.retry_policy: RetryPolicy = resolved_policy

        if client is None:
            self._client: HTTPClient | httpx.AsyncClient = httpx.AsyncClient(
                headers=self._headers(),
            )
            self._owns_client: bool = True
        else:
            self._client = client
            self._owns_client = False

    async def __aenter__(self) -> OverpassPlacesBackend:
        """Enter the async context manager and return ``self``.

        Returns:
            OverpassPlacesBackend: This backend instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the owned HTTP client when leaving the async context manager.

        Args:
            *_ (object): Standard exception tuple ignored on exit.
        """
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying ``httpx.AsyncClient`` if this backend owns it."""
        if self._owns_client:
            await self._client.aclose()

    def _headers(self) -> dict[str, str]:
        """Build the request headers required by the Overpass API.

        Returns:
            dict[str, str]: ``User-Agent`` and ``Accept`` headers.
        """
        return {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }

    def _build_selector_query(self, area_filter: str, *, timeout_s: int) -> str:
        """Build an Overpass QL query selecting named shops and configured amenities.

        Args:
            area_filter (str): Overpass spatial filter clause such as
                ``"(around:800,-23.5505,-46.6333)"`` or
                ``"(-23.6,-46.7,-23.5,-46.6)"``.
            timeout_s (int): Server-side Overpass timeout in seconds.

        Returns:
            str: Complete Overpass QL query string ending in ``out center;``.
        """
        statements: list[str] = [f'  node["name"]["shop"]{area_filter};']
        if self.amenity_types:
            pattern: str = "|".join(self.amenity_types)
            statements.append(
                f'  node["name"]["amenity"~"^({pattern})$"]{area_filter};'
            )
        statements.append(f'  way["name"]["shop"]{area_filter};')
        if self.amenity_types:
            pattern = "|".join(self.amenity_types)
            statements.append(f'  way["name"]["amenity"~"^({pattern})$"]{area_filter};')
        body: str = "\n".join(statements)
        return f"[out:json][timeout:{timeout_s}];\n(\n{body}\n);\nout center;"

    async def _post_query(self, query: str, *, timeout_s: int) -> dict[str, JsonValue]:
        """Execute an Overpass QL query via POST and decode the JSON object.

        Args:
            query (str): Validated Overpass QL query string.
            timeout_s (int): Server-side query timeout in seconds; the HTTP
                client timeout adds a safety margin on top of this value.

        Returns:
            dict[str, JsonValue]: Decoded JSON payload returned by Overpass.

        Raises:
            httpx.HTTPStatusError: When the final HTTP response is an error
                status after exhausting configured retries.
            httpx.HTTPError: When a network error persists across retries.
            ValueError: When the server returns a non-object JSON payload.
        """
        headers: dict[str, str] = self._headers()
        http_timeout: float = float(timeout_s) + _HTTP_TIMEOUT_MARGIN_SECONDS

        if isinstance(self._client, HTTPClient):
            response: httpx.Response = await self._client.post(
                self.base_url,
                data={"data": query},
                headers=headers,
                timeout=http_timeout,
            )
        else:
            response = await self._post_with_retry(
                self._client,
                query=query,
                headers=headers,
                timeout=http_timeout,
            )

        response.raise_for_status()
        decoded: JsonValue = response.json()
        if not isinstance(decoded, dict):
            raise ValueError("Overpass API response must be a JSON object")
        return decoded

    async def _post_with_retry(
        self,
        client: httpx.AsyncClient,
        *,
        query: str,
        headers: Mapping[str, str],
        timeout: float,
    ) -> httpx.Response:
        """POST ``query`` on an ``httpx.AsyncClient`` honoring :attr:`retry_policy`.

        Args:
            client (httpx.AsyncClient): Underlying httpx client.
            query (str): Overpass QL payload sent as form field ``data``.
            headers (Mapping[str, str]): Request headers.
            timeout (float): Per-attempt HTTP timeout in seconds.

        Returns:
            httpx.Response: The first non-retryable response, or the final
            response once ``retry_policy.max_attempts`` is exhausted.

        Raises:
            httpx.ConnectError: When connection failures exhaust all attempts.
            httpx.ReadTimeout: When read timeouts exhaust all attempts or
                ``retry_policy.retry_on_read_timeout`` is ``False``.
        """
        policy: RetryPolicy = self.retry_policy
        last_response: httpx.Response | None = None
        for attempt in range(1, policy.max_attempts + 1):
            try:
                response: httpx.Response = await client.post(
                    self.base_url,
                    data={"data": query},
                    headers=headers,
                    timeout=timeout,
                )
            except (httpx.ConnectError, httpx.ReadTimeout) as exc:
                is_read_timeout: bool = isinstance(exc, httpx.ReadTimeout)
                if attempt == policy.max_attempts or (
                    is_read_timeout and not policy.retry_on_read_timeout
                ):
                    raise
                await asyncio.sleep(policy.sleep_for(attempt))
                continue

            if response.status_code in policy.retry_statuses:
                last_response = response
                if attempt == policy.max_attempts:
                    return response
                await asyncio.sleep(policy.sleep_for(attempt))
                continue

            return response

        assert last_response is not None
        return last_response

    async def search_nearby(
        self,
        coordinate: Coordinate,
        *,
        radius_m: int = 800,
        timeout_s: int = 45,
    ) -> list[PlaceSchema]:
        """Search named shops and amenities around ``coordinate``.

        Args:
            coordinate (Coordinate): Center coordinate (WGS84).
            radius_m (int): Search radius in meters. Must be strictly positive.
                Defaults to ``800``.
            timeout_s (int): Overpass server timeout in seconds. Must be
                strictly positive. Defaults to ``45``.

        Returns:
            list[PlaceSchema]: Parsed places within the search radius. Empty
            when nothing matches.

        Raises:
            ValueError: When ``radius_m <= 0`` or ``timeout_s <= 0``.
            httpx.HTTPStatusError: When Overpass responds with a non-success
                status after retries.
            httpx.HTTPError: When a network error persists across retries.
        """
        if radius_m <= 0:
            raise ValueError("radius_m must be > 0")
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        area_filter: str = (
            f"(around:{radius_m},{coordinate.latitude},{coordinate.longitude})"
        )
        query: str = self._build_selector_query(area_filter, timeout_s=timeout_s)
        payload: dict[str, JsonValue] = await self._post_query(
            query, timeout_s=timeout_s
        )
        return parse_overpass_places(payload)

    async def search_bbox(
        self,
        bbox: BoundingBox,
        *,
        timeout_s: int = 180,
    ) -> list[PlaceSchema]:
        """Search named shops and amenities inside ``bbox`` in a single query.

        Args:
            bbox (BoundingBox): Axis-aligned geographic bounding box.
            timeout_s (int): Overpass server timeout in seconds. Must be
                strictly positive. Defaults to ``180``.

        Returns:
            list[PlaceSchema]: Parsed places inside ``bbox``. Empty when
            nothing matches.

        Raises:
            ValueError: When ``timeout_s <= 0`` or ``bbox`` has inverted bounds.
            httpx.HTTPStatusError: When Overpass responds with a non-success
                status after retries.
            httpx.HTTPError: When a network error persists across retries.
        """
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        if (
            bbox.min_latitude > bbox.max_latitude
            or bbox.min_longitude > bbox.max_longitude
        ):
            raise ValueError("bbox min coordinates must be <= max coordinates")
        area_filter: str = (
            f"({bbox.min_latitude},{bbox.min_longitude},"
            f"{bbox.max_latitude},{bbox.max_longitude})"
        )
        query: str = self._build_selector_query(area_filter, timeout_s=timeout_s)
        payload: dict[str, JsonValue] = await self._post_query(
            query, timeout_s=timeout_s
        )
        return parse_overpass_places(payload)

    async def fetch_tags(
        self,
        osm_id: str,
        *,
        timeout_s: int = 30,
    ) -> dict[str, str]:
        """Fetch raw OSM tags for a single element identified by ``osm_id``.

        Args:
            osm_id (str): Canonical OSM identifier (``"node/123"``,
                ``"way/456"`` or ``"relation/789"``). Strictly validated before
                interpolating into Overpass QL.
            timeout_s (int): Overpass server timeout in seconds. Must be
                strictly positive. Defaults to ``30``.

        Returns:
            dict[str, str]: Mapping of OSM tag keys to string values, or an
            empty dictionary when the element is absent or has no tags.

        Raises:
            ValueError: When ``osm_id`` is malformed or ``timeout_s <= 0``.
            httpx.HTTPStatusError: When Overpass responds with a non-success
                status after retries.
            httpx.HTTPError: When a network error persists across retries.
        """
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        osm_type, osm_number = _parse_osm_id(osm_id)
        query: str = (
            f"[out:json][timeout:{timeout_s}];\n{osm_type}({osm_number});\nout tags;"
        )
        payload: dict[str, JsonValue] = await self._post_query(
            query, timeout_s=timeout_s
        )
        elements: JsonValue = payload.get("elements")
        if not isinstance(elements, list) or not elements:
            return {}
        first: JsonValue = elements[0]
        if not isinstance(first, Mapping):
            return {}
        raw_tags: JsonValue = first.get("tags")
        if not isinstance(raw_tags, Mapping):
            return {}
        return {str(key): str(value) for key, value in raw_tags.items()}


__all__: list[str] = [
    "DEFAULT_OVERPASS_AMENITY_TYPES",
    "DEFAULT_OVERPASS_RETRY_STATUSES",
    "DEFAULT_OVERPASS_URL",
    "BoundingBoxPlacesBackend",
    "OverpassPlacesBackend",
    "PlaceSchema",
    "PlacesBackend",
    "parse_overpass_places",
]
