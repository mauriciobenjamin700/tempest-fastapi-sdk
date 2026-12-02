"""Schemas for the geolocation module — coordinates, grids and travel estimates."""

from __future__ import annotations

from decimal import Decimal

from pydantic import ConfigDict, Field

from tempest_fastapi_sdk.geo.enums import TravelModeEnum
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.utils import (
    LatitudeField,
    LongitudeField,
    NonNegativeFloatField,
)

DEFAULT_GRID_DECIMAL_PLACES: int = 2
"""Default number of decimal places for spatial grid cells (~1.11 km per step)."""


class Coordinate(BaseSchema):
    """A geographic point in decimal degrees (WGS84).

    Attributes:
        latitude: Latitude in decimal degrees, constrained to [-90, 90].
        longitude: Longitude in decimal degrees, constrained to [-180, 180].
    """

    latitude: LatitudeField = Field(
        title="Latitude",
        description="Latitude in decimal degrees (WGS84).",
        examples=[-23.5505],
    )
    longitude: LongitudeField = Field(
        title="Longitude",
        description="Longitude in decimal degrees (WGS84).",
        examples=[-46.6333],
    )


class TravelEstimate(BaseSchema):
    """An estimated road trip between two coordinates for a single mode.

    Attributes:
        mode: The travel mode the estimate was computed for.
        distance_km: Road distance in kilometers (never negative).
        duration_minutes: Estimated travel time in minutes (never negative).
        source: How the estimate was produced — ``"heuristic"`` (offline
            Haversine + circuity factor + average speed) or ``"osrm"``
            (real road routing via an OSRM server).
    """

    mode: TravelModeEnum = Field(
        title="Travel mode",
        description="The travel mode the estimate was computed for.",
        examples=[TravelModeEnum.CAR],
    )
    distance_km: NonNegativeFloatField = Field(
        title="Distance (km)",
        description="Road distance in kilometers.",
        examples=[12.4],
    )
    duration_minutes: NonNegativeFloatField = Field(
        title="Duration (min)",
        description="Estimated travel time in minutes.",
        examples=[18.6],
    )
    source: str = Field(
        default="heuristic",
        title="Estimate source",
        description='How the estimate was produced ("heuristic" or "osrm").',
        examples=["heuristic"],
    )
    geometry: list[Coordinate] = Field(
        default_factory=list,
        title="Route geometry",
        description=(
            "Decoded route polyline as ordered coordinates. Empty unless a "
            "routing backend was asked to include the geometry."
        ),
    )


class RouteThroughResult(BaseSchema):
    """A road route through two or more points, with one leg per stretch.

    ``legs[i]`` is the trip from ``points[i]`` to ``points[i + 1]``, so a
    route through ``N`` points has ``N - 1`` legs and their distances and
    durations add up to the totals (up to the routing server's own rounding).

    Attributes:
        mode: The travel mode the route was computed for.
        distance_km: Total road distance in kilometers.
        duration_minutes: Total travel time in minutes.
        source: How the route was produced — ``"osrm"`` or ``"heuristic"``
            (the offline :func:`~tempest_fastapi_sdk.geo.estimate_route_through`).
        geometry: The whole route as ordered coordinates. Empty unless the
            caller asked for it; the offline estimate draws straight lines
            between the points.
        legs: One :class:`TravelEstimate` per consecutive pair of points.
    """

    mode: TravelModeEnum = Field(
        title="Travel mode",
        description="The travel mode the route was computed for.",
        examples=[TravelModeEnum.CAR],
    )
    distance_km: NonNegativeFloatField = Field(
        title="Distance (km)",
        description="Total road distance in kilometers.",
        examples=[42.7],
    )
    duration_minutes: NonNegativeFloatField = Field(
        title="Duration (min)",
        description="Total travel time in minutes.",
        examples=[51.3],
    )
    source: str = Field(
        default="heuristic",
        title="Route source",
        description='How the route was produced ("heuristic" or "osrm").',
        examples=["osrm"],
    )
    geometry: list[Coordinate] = Field(
        default_factory=list,
        title="Route geometry",
        description=(
            "The whole route as ordered coordinates. Empty unless the "
            "caller asked for the geometry."
        ),
    )
    legs: list[TravelEstimate] = Field(
        default_factory=list,
        title="Legs",
        description="One estimate per consecutive pair of points, in order.",
    )


class BoundingBox(BaseSchema):
    """An axis-aligned latitude/longitude box (a coarse spatial pre-filter).

    A box is cheap to test in SQL (``lat BETWEEN ? AND ? AND lon BETWEEN
    ? AND ?``), so it is the fast first pass of a radius search: narrow to
    the box in the database, then refine with the exact
    :func:`~tempest_fastapi_sdk.geo.haversine_km` distance.

    Attributes:
        min_latitude: Southern edge, decimal degrees.
        max_latitude: Northern edge, decimal degrees.
        min_longitude: Western edge, decimal degrees.
        max_longitude: Eastern edge, decimal degrees.
    """

    min_latitude: LatitudeField = Field(
        title="Min latitude",
        description="Southern edge of the box (decimal degrees).",
        examples=[-23.6],
    )
    max_latitude: LatitudeField = Field(
        title="Max latitude",
        description="Northern edge of the box (decimal degrees).",
        examples=[-23.5],
    )
    min_longitude: LongitudeField = Field(
        title="Min longitude",
        description="Western edge of the box (decimal degrees).",
        examples=[-46.7],
    )
    max_longitude: LongitudeField = Field(
        title="Max longitude",
        description="Eastern edge of the box (decimal degrees).",
        examples=[-46.6],
    )

    def contains(self, point: Coordinate) -> bool:
        """Return whether ``point`` falls inside the box (edges included).

        Args:
            point: The coordinate to test.

        Returns:
            ``True`` when the point is within the box, edges inclusive.
        """
        return (
            self.min_latitude <= point.latitude <= self.max_latitude
            and self.min_longitude <= point.longitude <= self.max_longitude
        )


class GridCellSchema(BaseSchema):
    """An immutable, hashable cell on a decimal-degree spatial grid.

    Uses :class:`decimal.Decimal` so adjacent cell coordinates never suffer
    binary floating-point drift and can serve reliably as ``dict`` keys or
    ``set`` members for deduplication and tile caching.

    Attributes:
        latitude: Quantized cell latitude in decimal degrees, in ``[-90, 90]``.
        longitude: Quantized cell longitude in decimal degrees, in ``[-180, 180]``.
    """

    model_config = ConfigDict(frozen=True)

    latitude: Decimal = Field(
        ge=Decimal("-90"),
        le=Decimal("90"),
        allow_inf_nan=False,
        title="Grid cell latitude",
        description="Quantized cell latitude in decimal degrees (WGS84).",
        examples=[Decimal("-23.55")],
    )
    longitude: Decimal = Field(
        ge=Decimal("-180"),
        le=Decimal("180"),
        allow_inf_nan=False,
        title="Grid cell longitude",
        description="Quantized cell longitude in decimal degrees (WGS84).",
        examples=[Decimal("-46.63")],
    )

    def to_coordinate(self) -> Coordinate:
        """Convert this grid cell to a float-backed :class:`Coordinate`.

        Returns:
            Coordinate: The cell anchor as a :class:`Coordinate`.
        """
        return Coordinate(
            latitude=float(self.latitude),
            longitude=float(self.longitude),
        )


class GeocodeAddress(BaseSchema):
    """Structured address parts of a resolved place.

    Parsed from the ``address`` object a Nominatim entry carries when the
    request asks for ``addressdetails=1``. Every field is optional: the
    backend returns only what it knows about the matched place, so a
    coordinate in open country can yield a country and nothing else.

    Attributes:
        city: Municipality-level name. Nominatim spells it under four
            different keys — ``city``, ``town``, ``village`` and
            ``municipality`` — and a single entry can carry several at once
            (a village inside its town), so this is the first key present in
            that order, largest settlement first. Measured on payloads from
            ``nominatim.openstreetmap.org``: Teresina/PI answers ``city``,
            Coivaras/PI answers ``town``, São José da Tenda/PI answers
            ``town`` alongside ``village`` and ``hamlet``.
        state: First-level subdivision name (e.g. ``"Piauí"``), from
            ``address.state``.
        state_code: Short subdivision code, the part after the ``-`` of
            ``address["ISO3166-2-lvl4"]`` (``"BR-PI"`` → ``"PI"``). ``None``
            when the key is absent or carries no separator. A string, not an
            enum: the geocoder is worldwide.
        country: Country name as spelled by the backend (``"Brasil"``), from
            ``address.country``.
        country_code: ISO 3166-1 alpha-2 code uppercased (``"br"`` →
            ``"BR"``), from ``address.country_code``.
        postcode: Postal code of the place, from ``address.postcode``.
    """

    city: str | None = Field(
        default=None,
        title="City",
        description="Municipality-level name, when the backend returned one.",
        examples=["Teresina"],
    )
    state: str | None = Field(
        default=None,
        title="State",
        description="First-level subdivision name, when available.",
        examples=["Piauí"],
    )
    state_code: str | None = Field(
        default=None,
        title="State code",
        description="Short subdivision code (e.g. state abbreviation).",
        examples=["PI"],
    )
    country: str | None = Field(
        default=None,
        title="Country",
        description="Country name, when available.",
        examples=["Brasil"],
    )
    country_code: str | None = Field(
        default=None,
        title="Country code",
        description="ISO 3166-1 alpha-2 country code, uppercase.",
        examples=["BR"],
    )
    postcode: str | None = Field(
        default=None,
        title="Postcode",
        description="Postal code of the place, when it has one.",
        examples=["64001-490"],
    )


class GeocodeResult(BaseSchema):
    """A resolved place from a geocoding backend.

    Attributes:
        coordinate: The resolved point.
        display_name: Human-readable label the backend returned.
        place_type: Optional backend-specific place category
            (e.g. ``"city"``, ``"house"``), when available.
        address: Structured address parts, when the backend returned an
            ``address`` object — for Nominatim, whenever the request carried
            ``addressdetails=1``. ``None`` otherwise, which is what keeps
            this field backwards compatible with backends that never send
            one.
        bounding_box: Geographic extent enclosing the resolved place, when
            the backend provides one (Nominatim's ``boundingbox`` array of
            ``[south, north, west, east]``). ``None`` for backends that only
            return a point coordinate.
    """

    coordinate: Coordinate = Field(
        title="Coordinate",
        description="The resolved geographic point.",
    )
    display_name: str = Field(
        title="Display name",
        description="Human-readable label for the resolved place.",
        examples=["São Paulo, Região Sudeste, Brasil"],
    )
    place_type: str | None = Field(
        default=None,
        title="Place type",
        description="Backend-specific place category, when available.",
        examples=["city"],
    )
    address: GeocodeAddress | None = Field(
        default=None,
        title="Address",
        description="Structured address parts, when the backend returned them.",
    )
    bounding_box: BoundingBox | None = Field(
        default=None,
        title="Bounding box",
        description="Axis-aligned geographic extent of the place, when available.",
    )


class DistanceMatrix(BaseSchema):
    """A many-to-many distance/duration matrix between coordinate sets.

    ``distances_km[i][j]`` and ``durations_minutes[i][j]`` describe the
    trip from ``sources[i]`` to ``destinations[j]``.

    Attributes:
        sources: The origin coordinates, in row order.
        destinations: The destination coordinates, in column order.
        distances_km: Road distance per (source, destination) pair.
        durations_minutes: Travel time per (source, destination) pair.
        mode: The travel mode the matrix was computed for.
        source_label: How the matrix was produced (e.g. ``"osrm"``).
    """

    sources: list[Coordinate] = Field(
        default_factory=list,
        title="Sources",
        description="Origin coordinates, in row order.",
    )
    destinations: list[Coordinate] = Field(
        default_factory=list,
        title="Destinations",
        description="Destination coordinates, in column order.",
    )
    distances_km: list[list[float]] = Field(
        default_factory=list,
        title="Distances (km)",
        description="Road distance for each (source, destination) pair.",
    )
    durations_minutes: list[list[float]] = Field(
        default_factory=list,
        title="Durations (min)",
        description="Travel time for each (source, destination) pair.",
    )
    mode: TravelModeEnum = Field(
        default=TravelModeEnum.CAR,
        title="Travel mode",
        description="The travel mode the matrix was computed for.",
    )
    source_label: str = Field(
        default="osrm",
        title="Matrix source",
        description="How the matrix was produced.",
        examples=["osrm"],
    )


__all__: list[str] = [
    "DEFAULT_GRID_DECIMAL_PLACES",
    "BoundingBox",
    "Coordinate",
    "DistanceMatrix",
    "GeocodeAddress",
    "GeocodeResult",
    "GridCellSchema",
    "RouteThroughResult",
    "TravelEstimate",
]
