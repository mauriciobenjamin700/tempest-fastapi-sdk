"""Pure-Python spatial grid tiling over WGS84 coordinates (zero dependencies).

Partitions geographic bounding boxes into deterministic, fixed-precision
:class:`~tempest_fastapi_sdk.geo.GridCellSchema` cells backed by
:class:`decimal.Decimal`. Using ``Decimal`` arithmetic avoids binary
floating-point drift when stepping across cells or using cells as ``dict`` /
``set`` keys for deduplication and spatial caching.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from tempest_fastapi_sdk.geo.schemas import (
    DEFAULT_GRID_DECIMAL_PLACES,
    BoundingBox,
    Coordinate,
    GridCellSchema,
)

_MIN_LATITUDE: Decimal = Decimal("-90")
_MAX_LATITUDE: Decimal = Decimal("90")
_MIN_LONGITUDE: Decimal = Decimal("-180")
_MAX_LONGITUDE: Decimal = Decimal("180")


def _grid_step(decimal_places: int) -> Decimal:
    """Return the ``Decimal`` quantum for ``decimal_places``.

    Args:
        decimal_places: Non-negative number of decimal places.

    Returns:
        ``Decimal("10") ** -decimal_places`` (e.g. ``Decimal("0.01")`` for 2).

    Raises:
        ValueError: When ``decimal_places < 0``.
    """
    if decimal_places < 0:
        raise ValueError("decimal_places must be >= 0")
    return Decimal(1).scaleb(-decimal_places)


def _normalize_zero(value: Decimal, step: Decimal) -> Decimal:
    """Normalize negative zero to a positive quantized zero.

    Args:
        value: Quantized ``Decimal`` value.
        step: Grid quantum matching the target scale.

    Returns:
        ``Decimal("0")`` quantized to ``step`` when ``value == 0``, otherwise
        ``value`` unchanged.
    """
    if value == 0:
        return Decimal(0).quantize(step)
    return value


def round_to_grid(
    value: float | Decimal,
    *,
    decimal_places: int = DEFAULT_GRID_DECIMAL_PLACES,
) -> Decimal:
    """Quantize a coordinate component onto the grid using ``ROUND_HALF_UP``.

    Converts ``value`` via ``Decimal(str(value))`` before quantizing so binary
    float artifacts do not shift boundary values, and normalizes ``-0.00`` to
    ``0.00`` so zero never splits a key into two representations.

    Args:
        value: Latitude or longitude component to quantize.
        decimal_places: Number of decimal places for the grid resolution.
            Defaults to :data:`DEFAULT_GRID_DECIMAL_PLACES` (2, ~1.11 km per
            step of latitude).

    Returns:
        The quantized :class:`decimal.Decimal` coordinate component.

    Raises:
        ValueError: When ``decimal_places < 0`` or ``value`` is not finite
            (``NaN`` or ``Infinity``).
    """
    step: Decimal = _grid_step(decimal_places)
    decimal_value: Decimal = Decimal(str(value))
    if not decimal_value.is_finite():
        raise ValueError("value must be finite")
    rounded: Decimal = decimal_value.quantize(step, rounding=ROUND_HALF_UP)
    return _normalize_zero(rounded, step)


def cell_for(
    coordinate: Coordinate,
    *,
    decimal_places: int = DEFAULT_GRID_DECIMAL_PLACES,
) -> GridCellSchema:
    """Snap a :class:`Coordinate` to its containing :class:`GridCellSchema`.

    Args:
        coordinate: Geographic point to quantize.
        decimal_places: Number of decimal places for the grid resolution.
            Defaults to :data:`DEFAULT_GRID_DECIMAL_PLACES`.

    Returns:
        The quantized :class:`GridCellSchema` for ``coordinate``.

    Raises:
        ValueError: When ``decimal_places < 0``.
    """
    return GridCellSchema(
        latitude=round_to_grid(coordinate.latitude, decimal_places=decimal_places),
        longitude=round_to_grid(coordinate.longitude, decimal_places=decimal_places),
    )


def generate_grid(
    bbox: BoundingBox,
    *,
    decimal_places: int = DEFAULT_GRID_DECIMAL_PLACES,
) -> list[GridCellSchema]:
    """Generate all grid cells covering ``bbox`` from southwest to northeast.

    Steps strictly in :class:`decimal.Decimal` increments of ``10 ** -decimal_places``
    so there is zero floating-point drift and no duplicate cells. Both edges
    (rounded southwest corner through rounded northeast corner) are included.

    Args:
        bbox: Non-inverted geographic bounding box to tile.
        decimal_places: Number of decimal places for the grid resolution.
            Defaults to :data:`DEFAULT_GRID_DECIMAL_PLACES`.

    Returns:
        Ordered list of unique :class:`GridCellSchema` instances sweeping
        latitude from south to north and longitude from west to east.

    Raises:
        ValueError: When ``decimal_places < 0`` or ``bbox`` is inverted
            (``min_latitude > max_latitude`` or ``min_longitude > max_longitude``).
    """
    step: Decimal = _grid_step(decimal_places)
    if bbox.min_latitude > bbox.max_latitude or bbox.min_longitude > bbox.max_longitude:
        raise ValueError("bbox min coordinates must be <= max coordinates")

    start_lat: Decimal = round_to_grid(
        bbox.min_latitude,
        decimal_places=decimal_places,
    )
    end_lat: Decimal = round_to_grid(
        bbox.max_latitude,
        decimal_places=decimal_places,
    )
    start_lon: Decimal = round_to_grid(
        bbox.min_longitude,
        decimal_places=decimal_places,
    )
    end_lon: Decimal = round_to_grid(
        bbox.max_longitude,
        decimal_places=decimal_places,
    )

    cells: list[GridCellSchema] = []
    lat: Decimal = start_lat
    while lat <= end_lat:
        normalized_lat: Decimal = _normalize_zero(lat, step)
        lon: Decimal = start_lon
        while lon <= end_lon:
            normalized_lon: Decimal = _normalize_zero(lon, step)
            cells.append(
                GridCellSchema(
                    latitude=normalized_lat,
                    longitude=normalized_lon,
                )
            )
            lon += step
        lat += step
    return cells


def neighbor_cells(
    cell: GridCellSchema,
    *,
    decimal_places: int = DEFAULT_GRID_DECIMAL_PLACES,
) -> list[GridCellSchema]:
    """Return ``cell`` together with its 8 surrounding cells (3x3 neighborhood).

    Ordered from southwest to northeast (south-to-north rows, west-to-east
    columns). Offsets that would fall outside valid WGS84 bounds
    (latitude ``[-90, 90]``, longitude ``[-180, 180]``) are omitted rather
    than wrapping or emitting invalid cells, so interior cells return 9
    entries while pole or antimeridian boundary cells return 6 or 4 entries.

    Args:
        cell: Center grid cell.
        decimal_places: Number of decimal places defining the step size.
            Defaults to :data:`DEFAULT_GRID_DECIMAL_PLACES`.

    Returns:
        List of valid :class:`GridCellSchema` cells within the 3x3
        neighborhood (up to 9 cells, including the quantized center cell).

    Raises:
        ValueError: When ``decimal_places < 0``.
    """
    step: Decimal = _grid_step(decimal_places)
    center_lat: Decimal = round_to_grid(
        cell.latitude,
        decimal_places=decimal_places,
    )
    center_lon: Decimal = round_to_grid(
        cell.longitude,
        decimal_places=decimal_places,
    )

    cells: list[GridCellSchema] = []
    for dlat in (-1, 0, 1):
        lat: Decimal = center_lat + step * dlat
        if lat < _MIN_LATITUDE or lat > _MAX_LATITUDE:
            continue
        normalized_lat: Decimal = _normalize_zero(lat, step)
        for dlon in (-1, 0, 1):
            lon: Decimal = center_lon + step * dlon
            if lon < _MIN_LONGITUDE or lon > _MAX_LONGITUDE:
                continue
            normalized_lon: Decimal = _normalize_zero(lon, step)
            cells.append(
                GridCellSchema(
                    latitude=normalized_lat,
                    longitude=normalized_lon,
                )
            )
    return cells


__all__: list[str] = [
    "DEFAULT_GRID_DECIMAL_PLACES",
    "cell_for",
    "generate_grid",
    "neighbor_cells",
    "round_to_grid",
]
