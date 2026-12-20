"""Schemas for the geolocation module — coordinates, grids and travel estimates.

Re-exported from :mod:`tempest_geo.schemas` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.schemas import (
    DEFAULT_GRID_DECIMAL_PLACES as DEFAULT_GRID_DECIMAL_PLACES,
)
from tempest_geo.schemas import BoundingBox as BoundingBox
from tempest_geo.schemas import Coordinate as Coordinate
from tempest_geo.schemas import DistanceMatrix as DistanceMatrix
from tempest_geo.schemas import GeocodeAddress as GeocodeAddress
from tempest_geo.schemas import GeocodeResult as GeocodeResult
from tempest_geo.schemas import GridCellSchema as GridCellSchema
from tempest_geo.schemas import RouteThroughResult as RouteThroughResult
from tempest_geo.schemas import TravelEstimate as TravelEstimate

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
