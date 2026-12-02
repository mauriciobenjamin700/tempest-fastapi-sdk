"""Geocoding — address <-> coordinate — via Nominatim (OSM), no paid key.

`NominatimBackend` talks to any Nominatim HTTP server: the public
OpenStreetMap instance or a self-hosted one. The ``httpx.AsyncClient`` is
injected by the caller (leviathan pattern), so this module never imports
``httpx`` at import time and works without the ``[geo]`` extra until you
build a backend.

!!! warning "Public instance usage policy"
    The public ``nominatim.openstreetmap.org`` requires a descriptive
    ``User-Agent`` and caps you at ~1 request/second. Pass your own
    ``user_agent`` and self-host for anything at scale.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from pydantic import ValidationError

from tempest_fastapi_sdk.geo.schemas import (
    BoundingBox,
    Coordinate,
    GeocodeAddress,
    GeocodeResult,
)

if TYPE_CHECKING:
    import httpx

DEFAULT_NOMINATIM_BASE_URL: str = "https://nominatim.openstreetmap.org"
"""Public OSM Nominatim server. Rate-limited (~1 req/s), best-effort."""

_ADDRESS_CITY_KEYS: tuple[str, ...] = ("city", "town", "village", "municipality")


@runtime_checkable
class GeocodingBackend(Protocol):
    """A source of forward and reverse geocoding."""

    async def geocode(self, query: str) -> GeocodeResult | None:
        """Resolve a free-text address/place to a coordinate, or ``None``.

        Args:
            query (str): Free-form address to resolve.

        Returns:
            GeocodeResult | None: The best match, or ``None`` when nothing
                matched.
        """
        ...

    async def reverse(self, coordinate: Coordinate) -> GeocodeResult | None:
        """Resolve a coordinate to a place, or ``None``.

        Args:
            coordinate (Coordinate): The point to reverse-geocode.

        Returns:
            GeocodeResult | None: The best match, or ``None`` when nothing
                matched.
        """
        ...


class NominatimBackend:
    """Geocode through a Nominatim (OpenStreetMap) HTTP server.

    Both directions ask for ``format=jsonv2`` with ``addressdetails=1``, so
    the result carries the structured
    :class:`~tempest_fastapi_sdk.geo.GeocodeAddress` (city, state, country,
    postcode) and :class:`~tempest_fastapi_sdk.geo.BoundingBox` next to the
    free-text ``display_name``.

    Attributes:
        base_url: Root URL of the Nominatim server (no trailing slash needed).
        user_agent: Value sent as the ``User-Agent`` header (required by the
            public instance's usage policy).
        country_codes: Normalized comma-separated ISO 3166-1 alpha-2 country
            codes applied as default ``countrycodes`` on forward searches, or
            ``None`` when unrestricted.
        feature_type: Default Nominatim ``featureType`` filter on forward
            searches (e.g. ``"settlement"``), or ``None`` when unrestricted.
    """

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient,
        base_url: str = DEFAULT_NOMINATIM_BASE_URL,
        user_agent: str = "tempest-fastapi-sdk",
        language: str | None = None,
        country_codes: Sequence[str] | str | None = None,
        feature_type: str | None = None,
    ) -> None:
        """Initialize the backend.

        Args:
            http_client: An ``httpx.AsyncClient`` the caller owns and closes.
            base_url: Root URL of the Nominatim server.
            user_agent: ``User-Agent`` header (identify your app).
            language: Optional ``Accept-Language`` preference (e.g. ``"pt-BR"``).
            country_codes: Optional ISO 3166-1 alpha-2 country code filter
                (single string such as ``"BR"`` / ``"br,ar"`` or sequence such
                as ``["BR", "AR"]``), sent lowercased and comma-separated as
                ``countrycodes`` on ``geocode`` calls.
            feature_type: Optional Nominatim ``featureType`` filter (e.g.
                ``"country"``, ``"state"``, ``"city"``, ``"settlement"``) sent
                as ``featureType`` on ``geocode`` calls.
        """
        self._http: httpx.AsyncClient = http_client
        self.base_url: str = base_url.rstrip("/")
        self.user_agent: str = user_agent
        self._language: str | None = language
        self.country_codes: str | None = _normalize_country_codes(country_codes)
        self.feature_type: str | None = _normalize_feature_type(feature_type)

    def _headers(self) -> dict[str, str]:
        """Return the request headers (User-Agent + optional language)."""
        headers = {"User-Agent": self.user_agent}
        if self._language is not None:
            headers["Accept-Language"] = self._language
        return headers

    async def geocode(
        self,
        query: str,
        *,
        country_codes: Sequence[str] | str | None = None,
        feature_type: str | None = None,
    ) -> GeocodeResult | None:
        """Resolve a free-text address/place to a coordinate.

        Args:
            query: The address or place text (a street, city, CEP, …).
            country_codes: Optional per-call override for Nominatim's
                ``countrycodes`` query parameter. When omitted (``None``),
                falls back to :attr:`country_codes`. Passing an empty string
                or empty sequence disables the default filter for this call.
            feature_type: Optional per-call override for Nominatim's
                ``featureType`` query parameter (e.g. ``"settlement"``). When
                omitted (``None``), falls back to :attr:`feature_type`.
                Passing an empty string disables the default filter for this
                call.

        Returns:
            The best :class:`~tempest_fastapi_sdk.geo.GeocodeResult`, or
            ``None`` when nothing matches.

        Raises:
            RuntimeError: If the request fails.

        Notes:
            Any transport or parse failure is normalised into the
            backend's own error type, so callers branch on one
            exception instead of on httpx internals.
        """
        params: dict[str, str | int] = {
            "q": query,
            "format": "jsonv2",
            "limit": 1,
            "addressdetails": 1,
        }
        effective_country_codes: str | None = (
            self.country_codes
            if country_codes is None
            else _normalize_country_codes(country_codes)
        )
        if effective_country_codes is not None:
            params["countrycodes"] = effective_country_codes
        effective_feature_type: str | None = (
            self.feature_type
            if feature_type is None
            else _normalize_feature_type(feature_type)
        )
        if effective_feature_type is not None:
            params["featureType"] = effective_feature_type

        try:
            response = await self._http.get(
                f"{self.base_url}/search",
                params=params,
                headers=self._headers(),
            )
            response.raise_for_status()
            payload: list[dict[str, Any]] = response.json()
        except Exception as exc:
            raise RuntimeError(f"Nominatim geocode failed: {exc}") from exc

        if not payload:
            return None
        return self._to_result(payload[0])

    async def reverse(self, coordinate: Coordinate) -> GeocodeResult | None:
        """Resolve a coordinate to the nearest known place.

        Args:
            coordinate: The point to reverse-geocode.

        Returns:
            A :class:`~tempest_fastapi_sdk.geo.GeocodeResult`, or ``None``
            when the server reports no match.

        Raises:
            RuntimeError: If the request fails.

        Notes:
            Any transport or parse failure is normalised into the
            backend's own error type, so callers branch on one
            exception instead of on httpx internals.
        """
        try:
            response = await self._http.get(
                f"{self.base_url}/reverse",
                params={
                    "lat": coordinate.latitude,
                    "lon": coordinate.longitude,
                    "format": "jsonv2",
                    "addressdetails": 1,
                },
                headers=self._headers(),
            )
            response.raise_for_status()
            payload: dict[str, Any] = response.json()
        except Exception as exc:
            raise RuntimeError(f"Nominatim reverse failed: {exc}") from exc

        if "lat" not in payload or "lon" not in payload:
            return None
        return self._to_result(payload)

    @staticmethod
    def _to_result(entry: dict[str, Any]) -> GeocodeResult:
        """Map a Nominatim JSON entry to a :class:`GeocodeResult`."""
        return GeocodeResult(
            coordinate=Coordinate(
                latitude=float(entry["lat"]),
                longitude=float(entry["lon"]),
            ),
            display_name=str(entry.get("display_name", "")),
            place_type=entry.get("type") or entry.get("addresstype"),
            address=NominatimBackend._to_address(entry.get("address")),
            bounding_box=NominatimBackend._to_bounding_box(entry.get("boundingbox")),
        )

    @staticmethod
    def _to_bounding_box(raw: object) -> BoundingBox | None:
        """Read Nominatim's ``boundingbox`` array into a :class:`BoundingBox`.

        Nominatim encodes ``boundingbox`` as four numeric strings in the order
        ``[south, north, west, east]``. Missing, truncated, non-numeric,
        non-finite, out-of-range, or inverted arrays return ``None`` instead
        of failing the geocode call.

        Args:
            raw: The ``boundingbox`` value of a Nominatim entry.

        Returns:
            The parsed :class:`BoundingBox`, or ``None`` when absent or
            malformed.
        """
        if not isinstance(raw, (list, tuple)) or len(raw) != 4:
            return None
        parsed: list[float] = []
        for item in raw:
            if isinstance(item, bool) or not isinstance(item, (str, int, float)):
                return None
            try:
                value = float(item)
            except ValueError:
                return None
            if not math.isfinite(value):
                return None
            parsed.append(value)
        south, north, west, east = parsed
        if south > north or west > east:
            return None
        try:
            return BoundingBox(
                min_latitude=south,
                max_latitude=north,
                min_longitude=west,
                max_longitude=east,
            )
        except ValidationError:
            return None

    @staticmethod
    def _to_address(raw: object) -> GeocodeAddress | None:
        """Read Nominatim's ``address`` object into a :class:`GeocodeAddress`.

        The city is the first key of :data:`_ADDRESS_CITY_KEYS` present
        (``city``, ``town``, ``village``, ``municipality``): one entry can
        carry several — measured on the public instance, a point in São José
        da Tenda/PI returns ``town``, ``village`` and ``hamlet`` together —
        and the outermost settlement is the one a service wants to store.
        ``state_code`` comes from the ``ISO3166-2-lvl4`` key (``"BR-PI"`` →
        ``"PI"``), and ``country_code`` is uppercased because Nominatim
        spells it lowercase (``"br"``, measured).

        Args:
            raw: The ``address`` value of a Nominatim entry.

        Returns:
            The structured address, or ``None`` when the entry carries no
            address object — the answer for payloads fetched without
            ``addressdetails=1`` and for backends that do not send one.
        """
        if not isinstance(raw, dict) or not raw:
            return None
        address: dict[str, Any] = raw

        city: str | None = None
        for key in _ADDRESS_CITY_KEYS:
            city = _text(address.get(key))
            if city is not None:
                break

        iso = _text(address.get("ISO3166-2-lvl4"))
        state_code: str | None = None
        if iso is not None and "-" in iso:
            state_code = iso.split("-", 1)[1] or None

        country_code = _text(address.get("country_code"))
        return GeocodeAddress(
            city=city,
            state=_text(address.get("state")),
            state_code=state_code,
            country=_text(address.get("country")),
            country_code=country_code.upper() if country_code is not None else None,
            postcode=_text(address.get("postcode")),
        )


def _normalize_country_codes(
    country_codes: Sequence[str] | str | None,
) -> str | None:
    """Normalize country codes to a lowercase comma-separated Nominatim string.

    Args:
        country_codes: A single code, a comma-separated string, a sequence of
            codes, or ``None``.

    Returns:
        Lowercase comma-separated ISO 3166-1 alpha-2 codes, or ``None`` when
        no non-empty code remains.
    """
    if country_codes is None:
        return None
    raw_parts: list[str] = (
        country_codes.split(",")
        if isinstance(country_codes, str)
        else [part for item in country_codes for part in item.split(",")]
    )
    normalized: list[str] = [
        code for item in raw_parts if (code := item.strip().lower())
    ]
    return ",".join(normalized) if normalized else None


def _normalize_feature_type(feature_type: str | None) -> str | None:
    """Strip whitespace from a Nominatim ``featureType`` filter.

    Args:
        feature_type: Feature type name or ``None``.

    Returns:
        Trimmed feature type string, or ``None`` when absent or blank.
    """
    if feature_type is None:
        return None
    cleaned: str = feature_type.strip()
    return cleaned or None


def _text(value: object) -> str | None:
    """Return a payload value as a non-empty string, or ``None``.

    Args:
        value: Any value read out of a Nominatim payload.

    Returns:
        The value as text, or ``None`` when it is missing or empty — the
        distinction a consumer needs between "absent" and "present".
    """
    if value is None:
        return None
    return str(value) or None


__all__: list[str] = [
    "DEFAULT_NOMINATIM_BASE_URL",
    "GeocodingBackend",
    "NominatimBackend",
]
