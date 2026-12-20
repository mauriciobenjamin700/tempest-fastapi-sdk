"""Offline spatial geometry — pure math, no dependencies, no network.

Re-exported from :mod:`tempest_geo.geometry` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.geometry import bounding_box as bounding_box
from tempest_geo.geometry import destination_point as destination_point
from tempest_geo.geometry import initial_bearing as initial_bearing
from tempest_geo.geometry import nearest as nearest
from tempest_geo.geometry import path_length_km as path_length_km
from tempest_geo.geometry import point_in_polygon as point_in_polygon
from tempest_geo.geometry import polygon_area_km2 as polygon_area_km2
from tempest_geo.geometry import within_radius as within_radius

__all__: list[str] = [
    "bounding_box",
    "destination_point",
    "initial_bearing",
    "nearest",
    "path_length_km",
    "point_in_polygon",
    "polygon_area_km2",
    "within_radius",
]
