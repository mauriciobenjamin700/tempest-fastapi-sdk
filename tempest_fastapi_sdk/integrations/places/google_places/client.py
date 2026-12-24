"""Async client and HTTP factory for the Google Places API (New) v1.

Implements :class:`~tempest_fastapi_sdk.geo.PlacesBackend` so services can swap
between OpenStreetMap's :class:`~tempest_fastapi_sdk.geo.OverpassPlacesBackend`,
:class:`GooglePlacesClient` and
:class:`~tempest_fastapi_sdk.testing.fakes.FakePlacesBackend` without changing
domain logic.

Nearby searches target ``POST /v1/places:searchNearby`` with a lean default
``X-Goog-FieldMask`` (keeping billing predictable) and normalize each result
into :class:`~tempest_fastapi_sdk.geo.PlaceSchema`. Place Details and website
lookups target ``GET /v1/places/{place_id}``, reject path-traversal identifiers
before sending network traffic, treat ``404`` as ``None``, and surface other
failures as :class:`~tempest_fastapi_sdk.exceptions.GooglePlacesException`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Final
from urllib.parse import quote

import httpx
from pydantic import JsonValue
from tempest_geo.places import PlaceSchema
from tempest_geo.schemas import Coordinate

from tempest_fastapi_sdk.core.redaction import RedactionPolicy
from tempest_fastapi_sdk.settings.google_places import (
    DEFAULT_GOOGLE_PLACES_BASE_URL as _DEFAULT_GOOGLE_PLACES_BASE_URL,
)
from tempest_fastapi_sdk.utils.http_client import CircuitOpenError, HTTPClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy

if TYPE_CHECKING:
    from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

DEFAULT_GOOGLE_PLACES_BASE_URL: Final[str] = _DEFAULT_GOOGLE_PLACES_BASE_URL
"""Default root URL of the Google Places API (New) v1."""

GOOGLE_PLACES_API_KEY_HEADER: Final[str] = "X-Goog-Api-Key"
"""Header carrying the Google Cloud API key on every request."""

GOOGLE_PLACES_FIELD_MASK_HEADER: Final[str] = "X-Goog-FieldMask"
"""Header naming the response fields requested from Places API (New) v1."""

GOOGLE_PLACES_SOURCE: Final[str] = "google_places"
"""``PlaceSchema.source`` value attached to normalized Google Places records."""

MAX_NEARBY_RESULTS: Final[int] = 20
"""Maximum ``maxResultCount`` accepted by ``POST /v1/places:searchNearby``."""

DEFAULT_NEARBY_FIELD_MASK: Final[tuple[str, ...]] = (
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.location",
    "places.types",
    "places.rating",
    "places.internationalPhoneNumber",
    "places.websiteUri",
)
"""Default lean ``X-Goog-FieldMask`` for :meth:`GooglePlacesClient.search_nearby`."""

DEFAULT_DETAILS_FIELD_MASK: Final[tuple[str, ...]] = (
    "id",
    "displayName",
    "websiteUri",
)
"""Default ``X-Goog-FieldMask`` for :meth:`GooglePlacesClient.get_place_details`."""

WEBSITE_FIELD_MASK: Final[tuple[str, ...]] = ("websiteUri",)
"""Minimal ``X-Goog-FieldMask`` for :meth:`GooglePlacesClient.get_place_website`."""

_REDACTION: Final[RedactionPolicy] = RedactionPolicy()
_PLACES_RESOURCE_PREFIX: Final[str] = "places/"


def _clean_str(value: JsonValue) -> str | None:
    """Return a stripped non-empty string for string JSON values, else ``None``.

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
        value (JsonValue): Candidate numeric field.

    Returns:
        float | None: Finite float value, or ``None`` when not a valid number.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    numeric: float = float(value)
    return numeric if math.isfinite(numeric) else None


def _extract_coordinate(item: Mapping[str, JsonValue]) -> Coordinate | None:
    """Extract a WGS84 :class:`Coordinate` from a Google Places ``location`` field.

    Args:
        item (Mapping[str, JsonValue]): Raw Google Places ``Place`` object.

    Returns:
        Coordinate | None: Validated coordinate, or ``None`` when ``location``
        is absent or out of WGS84 bounds.
    """
    raw_location: JsonValue = item.get("location")
    if not isinstance(raw_location, Mapping):
        return None
    lat: float | None = _coerce_finite_float(raw_location.get("latitude"))
    lon: float | None = _coerce_finite_float(raw_location.get("longitude"))
    if lat is None or lon is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    return Coordinate(latitude=lat, longitude=lon)


def _extract_categories(item: Mapping[str, JsonValue]) -> list[str]:
    """Extract deduplicated category labels from a Google Places ``types`` list.

    Args:
        item (Mapping[str, JsonValue]): Raw Google Places ``Place`` object.

    Returns:
        list[str]: Ordered, unique category strings. Empty when ``types`` is
        absent or not a list.
    """
    raw_types: JsonValue = item.get("types")
    if not isinstance(raw_types, list):
        return []
    categories: list[str] = []
    seen: set[str] = set()
    for entry in raw_types:
        cleaned: str | None = _clean_str(entry)
        if cleaned is not None and cleaned not in seen:
            seen.add(cleaned)
            categories.append(cleaned)
    return categories


def _validate_place_id(place_id: str) -> tuple[str, str]:
    """Validate a Google Place ID and percent-encode it as a single path segment.

    Rejects empty or whitespace-only values, dot segments (``.``, ``..``),
    embedded ``..``, forward slashes, backslashes, and control characters so an
    untrusted identifier cannot traverse or retarget ``/v1/places/{place_id}``.

    Args:
        place_id (str): Raw Google Place identifier (for example
            ``"ChIJN1t_tDeuEmsRUsoyG83frY4"``).

    Returns:
        tuple[str, str]: ``(cleaned_place_id, percent_encoded_place_id)``.

    Raises:
        ValueError: When ``place_id`` is empty or contains path-traversal or
            path-separator characters.
    """
    if not isinstance(place_id, str):
        raise ValueError(f"place_id must be a non-empty string, got {place_id!r}")
    cleaned: str = place_id.strip()
    if (
        not cleaned
        or cleaned in {".", ".."}
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned)
    ):
        raise ValueError(
            "place_id must be a non-empty single path segment without '/', "
            f"'\\\\', '..' or control characters; got {place_id!r}"
        )
    return cleaned, quote(cleaned, safe="")


def _format_field_mask(field_mask: Sequence[str]) -> str:
    """Validate and join a field mask sequence into an ``X-Goog-FieldMask`` value.

    Args:
        field_mask (Sequence[str]): Non-empty sequence of Google Places field
            paths (for example ``("places.id", "places.displayName")``).

    Returns:
        str: Comma-separated, deduplicated field mask string preserving order.

    Raises:
        ValueError: When ``field_mask`` is a bare string/bytes, empty, or
            contains blank entries or header-breaking characters.
    """
    if isinstance(field_mask, str | bytes):
        raise ValueError(
            "field_mask must be a sequence of field names, not a bare string"
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_field in field_mask:
        if not isinstance(raw_field, str):
            raise ValueError(
                f"field_mask entries must be non-empty strings, got {raw_field!r}"
            )
        entry: str = raw_field.strip()
        if not entry or "," in entry or "\r" in entry or "\n" in entry:
            raise ValueError(f"invalid field_mask entry: {raw_field!r}")
        if entry not in seen:
            seen.add(entry)
            cleaned.append(entry)
    if not cleaned:
        raise ValueError("field_mask must contain at least one field name")
    return ",".join(cleaned)


def _validate_included_types(included_types: Sequence[str]) -> list[str]:
    """Validate and deduplicate ``includedTypes`` values for ``searchNearby``.

    Args:
        included_types (Sequence[str]): Google Places Table A type identifiers
            (for example ``("restaurant", "cafe")``).

    Returns:
        list[str]: Ordered, deduplicated list of non-empty type names.

    Raises:
        ValueError: When ``included_types`` is a bare string/bytes or contains
            a non-string or blank entry.
    """
    if isinstance(included_types, str | bytes):
        raise ValueError(
            "included_types must be a sequence of place type names, not a bare string"
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw_type in included_types:
        if not isinstance(raw_type, str) or not raw_type.strip():
            raise ValueError(
                f"included_types entries must be non-empty strings, got {raw_type!r}"
            )
        item: str = raw_type.strip()
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


def _error_from_response(response: httpx.Response) -> GooglePlacesException:
    """Translate a non-2xx Google Places response into :class:`GooglePlacesException`.

    Reads ``error.status`` (falling back to ``error.errors[0].reason``) and
    ``error.message`` from Google's standard error envelope and redacts any
    sensitive tokens before attaching the message.

    Args:
        response (httpx.Response): Failed upstream HTTP response.

    Returns:
        GooglePlacesException: Typed exception carrying ``upstream_status`` and
        ``reason``.
    """
    reason: str | None = None
    upstream_message: str = ""
    body: object
    try:
        body = response.json()
    except ValueError:
        body = None

    error: object = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        raw_message: object = error.get("message")
        if isinstance(raw_message, str):
            upstream_message = raw_message.strip()
        raw_status: object = error.get("status")
        if isinstance(raw_status, str) and raw_status.strip():
            reason = raw_status.strip()
        if reason is None:
            raw_errors: object = error.get("errors")
            if (
                isinstance(raw_errors, list)
                and raw_errors
                and isinstance(raw_errors[0], dict)
            ):
                first_reason: object = raw_errors[0].get("reason")
                if isinstance(first_reason, str) and first_reason.strip():
                    reason = first_reason.strip()

    from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

    summary: str = f"Google Places answered {response.status_code} {reason or 'error'}"
    raw_full: str = f"{summary}: {upstream_message}" if upstream_message else summary
    return GooglePlacesException(
        upstream_status=response.status_code,
        reason=reason,
        message=_REDACTION.redact_text(raw_full),
    )


def _parse_google_place_item(
    item: Mapping[str, JsonValue],
    *,
    fallback_id: str | None = None,
    require_name: bool = True,
) -> PlaceSchema | None:
    """Normalize a single Google Places ``Place`` mapping into :class:`PlaceSchema`.

    Args:
        item (Mapping[str, JsonValue]): Raw Google Places ``Place`` object.
        fallback_id (str | None): Place ID to use when the response field mask
            omitted ``id`` and ``name``.
        require_name (bool): When ``True``, items missing a non-empty
            ``displayName`` return ``None``. When ``False``, missing names
            normalize to ``""``.

    Returns:
        PlaceSchema | None: Normalized place, or ``None`` when required fields
        are missing.
    """
    place_id: str | None = _clean_str(item.get("id"))
    if place_id is None:
        resource_name: str | None = _clean_str(item.get("name"))
        if resource_name is not None and resource_name.startswith(
            _PLACES_RESOURCE_PREFIX
        ):
            candidate: str = resource_name.removeprefix(_PLACES_RESOURCE_PREFIX).strip()
            if candidate:
                place_id = candidate
    if place_id is None:
        place_id = fallback_id
    if place_id is None:
        return None

    raw_display_name: JsonValue = item.get("displayName")
    name: str | None
    if isinstance(raw_display_name, Mapping):
        name = _clean_str(raw_display_name.get("text"))
    else:
        name = _clean_str(raw_display_name)
    if name is None:
        if require_name:
            return None
        name = ""

    coordinate: Coordinate | None = _extract_coordinate(item)
    address: str | None = _clean_str(item.get("formattedAddress"))
    categories: list[str] = _extract_categories(item)
    rating: float | None = _coerce_finite_float(item.get("rating"))
    phone: str | None = _clean_str(item.get("internationalPhoneNumber")) or _clean_str(
        item.get("nationalPhoneNumber")
    )
    website_uri: str | None = _clean_str(item.get("websiteUri"))

    return PlaceSchema(
        source=GOOGLE_PLACES_SOURCE,
        external_id=place_id,
        name=name,
        coordinate=coordinate,
        address=address,
        categories=categories,
        phone=phone,
        website_uri=website_uri,
        rating=rating,
        raw_data=dict(item),
    )


def parse_google_place(item: Mapping[str, JsonValue]) -> PlaceSchema | None:
    """Parse one Google Places API (New) v1 ``Place`` into :class:`PlaceSchema`.

    Items without an identifier (``id`` or ``name`` starting with ``"places/"``)
    or without a non-empty ``displayName.text`` return ``None``. Optional fields
    (such as ``location``, ``formattedAddress``, ``types``, ``rating``,
    ``internationalPhoneNumber`` and ``websiteUri``) are populated when present
    and left as ``None`` / ``[]`` when omitted by the field mask.

    Args:
        item (Mapping[str, JsonValue]): Decoded JSON object representing one
            Google Places ``Place`` resource.

    Returns:
        PlaceSchema | None: Normalized place with ``source="google_places"``,
        or ``None`` when ``id`` or ``displayName`` is absent.
    """
    return _parse_google_place_item(item, fallback_id=None, require_name=True)


def parse_google_places(payload: Mapping[str, JsonValue]) -> list[PlaceSchema]:
    """Parse a Google Places ``searchNearby`` payload into :class:`PlaceSchema` items.

    Pure function with zero I/O, used by :meth:`GooglePlacesClient.search_nearby`
    and offline fixture tests. Entries missing an ``id`` or ``displayName`` are
    silently skipped; payloads without a ``places`` list return ``[]``.

    Args:
        payload (Mapping[str, JsonValue]): Decoded JSON body returned by
            ``POST /v1/places:searchNearby`` (``{"places": [...]}``).

    Returns:
        list[PlaceSchema]: Normalized places with ``source="google_places"``.
        Empty when ``places`` is missing or empty.
    """
    raw_places: JsonValue = payload.get("places")
    if not isinstance(raw_places, list):
        return []
    places: list[PlaceSchema] = []
    for item in raw_places:
        if not isinstance(item, Mapping):
            continue
        parsed: PlaceSchema | None = parse_google_place(item)
        if parsed is not None:
            places.append(parsed)
    return places


def google_places_http_client(
    api_key: str,
    *,
    base_url: str = DEFAULT_GOOGLE_PLACES_BASE_URL,
    timeout: float = 10.0,
    retry_policy: RetryPolicy | None = None,
    extra_headers: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> HTTPClient:
    """Build an :class:`HTTPClient` configured for the Google Places API (New) v1.

    Attaches ``api_key`` under the ``X-Goog-Api-Key`` default header (never in
    query parameters) and validates credentials and timeout up front.

    Args:
        api_key (str): Google Cloud API key with Places API (New) enabled.
            Blank strings are rejected with ``ValueError``.
        base_url (str): Root URL of the Google Places API. Trailing slashes are
            stripped; blank strings are rejected with ``ValueError``. Defaults
            to :data:`DEFAULT_GOOGLE_PLACES_BASE_URL`.
        timeout (float): Per-request timeout in seconds. Must be a positive
            finite number. Defaults to ``10.0``.
        retry_policy (RetryPolicy | None): Optional retry policy. ``None`` keeps
            the :class:`HTTPClient` default.
        extra_headers (Mapping[str, str] | None): Additional default headers
            merged on top of the authentication and ``Accept`` headers.
        transport (httpx.AsyncBaseTransport | None): Optional transport
            override (for example ``httpx.MockTransport`` in offline tests).

    Returns:
        HTTPClient: Configured async HTTP client ready to pass to
        :class:`GooglePlacesClient`.

    Raises:
        ValueError: When ``api_key`` or ``base_url`` is empty/blank, or when
            ``timeout`` is not a positive finite number.
    """
    cleaned_api_key: str = api_key.strip()
    if not cleaned_api_key:
        raise ValueError("api_key must be a non-empty string")
    cleaned_base_url: str = base_url.strip().rstrip("/")
    if not cleaned_base_url:
        raise ValueError("base_url must be a non-empty URL")
    if isinstance(timeout, bool) or not math.isfinite(timeout) or timeout <= 0.0:
        raise ValueError("timeout must be a positive finite number")

    headers: dict[str, str] = {
        GOOGLE_PLACES_API_KEY_HEADER: cleaned_api_key,
        "Accept": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)
    return HTTPClient(
        base_url=cleaned_base_url,
        timeout=timeout,
        retry_policy=retry_policy,
        default_headers=headers,
        transport=transport,
    )


class GooglePlacesClient:
    """Async Google Places API (New) v1 client implementing :class:`PlacesBackend`.

    Wraps an injected :class:`~tempest_fastapi_sdk.utils.HTTPClient` (typically
    built via :func:`google_places_http_client`), so the caller owns the
    connection pool lifecycle, retry policy and circuit breaker.

    Satisfies :class:`~tempest_fastapi_sdk.geo.PlacesBackend` so domain services
    can switch between :class:`~tempest_fastapi_sdk.geo.OverpassPlacesBackend`,
    :class:`GooglePlacesClient` and
    :class:`~tempest_fastapi_sdk.testing.fakes.FakePlacesBackend` through a
    single protocol.
    """

    def __init__(self, client: HTTPClient) -> None:
        """Initialize the Google Places client.

        Args:
            client (HTTPClient): Pre-configured HTTP client pointing at the
                Google Places API with ``X-Goog-Api-Key`` in its default
                headers (for example from :func:`google_places_http_client`).
        """
        self._client: HTTPClient = client

    async def _send(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        json_body: Mapping[str, JsonValue] | None = None,
    ) -> httpx.Response:
        """Send an HTTP request and map failures to :class:`GooglePlacesException`.

        Args:
            method (str): HTTP method (``"GET"`` or ``"POST"``).
            path (str): Relative API path under the configured base URL.
            headers (Mapping[str, str]): Per-request headers (such as
                ``X-Goog-FieldMask``).
            json_body (Mapping[str, JsonValue] | None): Optional JSON body for
                ``POST`` requests.

        Returns:
            httpx.Response: Raw HTTP response returned by the upstream server.

        Raises:
            GooglePlacesException: When the circuit breaker is open or an
                ``httpx.HTTPError`` occurs before a response is received.
        """
        try:
            return await self._client.request(
                method,
                path,
                headers=headers,
                json=json_body,
            )
        except CircuitOpenError as exc:
            from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

            raise GooglePlacesException(
                upstream_status=None,
                reason="circuit_open",
                message=f"Google Places circuit breaker is open for host {exc.host!r}",
            ) from exc
        except httpx.HTTPError as exc:
            from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

            raise GooglePlacesException(
                upstream_status=None,
                reason="transport_error",
                message=f"Could not reach Google Places ({type(exc).__name__})",
            ) from exc

    @staticmethod
    def _decode_json_object(response: httpx.Response) -> dict[str, JsonValue]:
        """Decode a 2xx response body as a JSON object.

        Args:
            response (httpx.Response): Successful upstream response.

        Returns:
            dict[str, JsonValue]: Decoded JSON object.

        Raises:
            GooglePlacesException: When the body is not valid JSON or is not a
                JSON object.
        """
        try:
            decoded: JsonValue = response.json()
        except ValueError as exc:
            from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

            raise GooglePlacesException(
                upstream_status=response.status_code,
                reason="malformed_response",
                message="Google Places returned invalid JSON",
            ) from exc
        if not isinstance(decoded, dict):
            from tempest_fastapi_sdk.exceptions.integration import GooglePlacesException

            raise GooglePlacesException(
                upstream_status=response.status_code,
                reason="malformed_response",
                message="Google Places response must be a JSON object",
            )
        return decoded

    async def search_nearby(
        self,
        coordinate: Coordinate,
        *,
        radius_m: int = 800,
        included_types: Sequence[str] = (),
        max_results: int = MAX_NEARBY_RESULTS,
        field_mask: Sequence[str] = DEFAULT_NEARBY_FIELD_MASK,
    ) -> list[PlaceSchema]:
        """Search POIs around ``coordinate`` via ``POST /v1/places:searchNearby``.

        Args:
            coordinate (Coordinate): Center point of the circular search area.
            radius_m (int): Search radius in meters. Must be strictly positive.
                Defaults to ``800``.
            included_types (Sequence[str]): Optional Google Places Table A type
                filters (for example ``("restaurant", "cafe")``). Omitted from
                the request body when empty.
            max_results (int): Maximum number of results requested
                (``maxResultCount``). Must be between ``1`` and ``20``.
                Defaults to ``20``.
            field_mask (Sequence[str]): Non-empty sequence of Google Places
                field paths sent in ``X-Goog-FieldMask``. Defaults to
                :data:`DEFAULT_NEARBY_FIELD_MASK`.

        Returns:
            list[PlaceSchema]: Normalized places with ``source="google_places"``.
            Empty when Google Places returns no matches.

        Raises:
            ValueError: When ``radius_m <= 0``, ``max_results`` is outside
                ``1..20``, ``field_mask`` is empty/invalid, or
                ``included_types`` contains blank entries.
            GooglePlacesException: When Google Places responds with a non-2xx
                status, a transport/circuit-breaker error occurs, or the
                response body is not a JSON object.
        """
        if isinstance(radius_m, bool) or radius_m <= 0:
            raise ValueError(f"radius_m must be > 0, got {radius_m!r}")
        if isinstance(max_results, bool) or not (
            1 <= max_results <= MAX_NEARBY_RESULTS
        ):
            raise ValueError(
                f"max_results must be between 1 and {MAX_NEARBY_RESULTS}, "
                f"got {max_results!r}"
            )
        mask_header: str = _format_field_mask(field_mask)
        validated_types: list[str] = _validate_included_types(included_types)

        payload: dict[str, JsonValue] = {
            "locationRestriction": {
                "circle": {
                    "center": {
                        "latitude": coordinate.latitude,
                        "longitude": coordinate.longitude,
                    },
                    "radius": float(radius_m),
                }
            },
            "maxResultCount": max_results,
        }
        if validated_types:
            payload["includedTypes"] = list(validated_types)

        response: httpx.Response = await self._send(
            "POST",
            "/v1/places:searchNearby",
            headers={GOOGLE_PLACES_FIELD_MASK_HEADER: mask_header},
            json_body=payload,
        )
        if response.status_code < 200 or response.status_code >= 300:
            raise _error_from_response(response)
        decoded: dict[str, JsonValue] = self._decode_json_object(response)
        return parse_google_places(decoded)

    async def get_place_details(
        self,
        place_id: str,
        *,
        field_mask: Sequence[str] = DEFAULT_DETAILS_FIELD_MASK,
    ) -> PlaceSchema | None:
        """Fetch details for a single place via ``GET /v1/places/{place_id}``.

        Args:
            place_id (str): Google Place ID (single path segment, without the
                ``"places/"`` prefix). Empty values, ``/``, ``\\`` and ``..``
                are rejected with ``ValueError`` before sending any request.
            field_mask (Sequence[str]): Non-empty sequence of Google Places
                field names sent in ``X-Goog-FieldMask``. Defaults to
                :data:`DEFAULT_DETAILS_FIELD_MASK`
                (``("id", "displayName", "websiteUri")``).

        Returns:
            PlaceSchema | None: Normalized place record, or ``None`` when
            Google Places answers ``404``.

        Raises:
            ValueError: When ``place_id`` or ``field_mask`` is invalid.
            GooglePlacesException: When Google Places answers with a non-2xx
                status other than ``404``, a transport/circuit-breaker error
                occurs, or the response body is malformed.
        """
        cleaned_id, encoded_id = _validate_place_id(place_id)
        mask_header: str = _format_field_mask(field_mask)
        response: httpx.Response = await self._send(
            "GET",
            f"/v1/places/{encoded_id}",
            headers={GOOGLE_PLACES_FIELD_MASK_HEADER: mask_header},
        )
        if response.status_code == 404:
            return None
        if response.status_code < 200 or response.status_code >= 300:
            raise _error_from_response(response)
        decoded: dict[str, JsonValue] = self._decode_json_object(response)
        return _parse_google_place_item(
            decoded,
            fallback_id=cleaned_id,
            require_name=False,
        )

    async def get_place_website(self, place_id: str) -> str | None:
        """Fetch only the ``websiteUri`` of a place using a minimal field mask.

        Issues ``GET /v1/places/{place_id}`` with
        ``X-Goog-FieldMask: websiteUri`` so billing stays restricted to the
        single requested field.

        Args:
            place_id (str): Google Place ID (single path segment, without the
                ``"places/"`` prefix). Empty values, ``/``, ``\\`` and ``..``
                are rejected with ``ValueError``.

        Returns:
            str | None: Trimmed website URL when present, or ``None`` when the
            place has no website or Google Places answers ``404``.

        Raises:
            ValueError: When ``place_id`` is invalid.
            GooglePlacesException: When Google Places answers with a non-2xx
                status other than ``404``, a transport/circuit-breaker error
                occurs, or the response body is malformed.
        """
        _, encoded_id = _validate_place_id(place_id)
        mask_header: str = _format_field_mask(WEBSITE_FIELD_MASK)
        response: httpx.Response = await self._send(
            "GET",
            f"/v1/places/{encoded_id}",
            headers={GOOGLE_PLACES_FIELD_MASK_HEADER: mask_header},
        )
        if response.status_code == 404:
            return None
        if response.status_code < 200 or response.status_code >= 300:
            raise _error_from_response(response)
        decoded: dict[str, JsonValue] = self._decode_json_object(response)
        return _clean_str(decoded.get("websiteUri"))


__all__: list[str] = [
    "DEFAULT_DETAILS_FIELD_MASK",
    "DEFAULT_GOOGLE_PLACES_BASE_URL",
    "DEFAULT_NEARBY_FIELD_MASK",
    "GOOGLE_PLACES_API_KEY_HEADER",
    "GOOGLE_PLACES_FIELD_MASK_HEADER",
    "GOOGLE_PLACES_SOURCE",
    "MAX_NEARBY_RESULTS",
    "WEBSITE_FIELD_MASK",
    "GooglePlacesClient",
    "google_places_http_client",
    "parse_google_place",
    "parse_google_places",
]
