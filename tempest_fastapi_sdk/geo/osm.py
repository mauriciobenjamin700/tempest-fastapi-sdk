"""OpenStreetMap excerpt → :class:`RoadGraph`, with no GIS dependency.

Re-exported from :mod:`tempest_geo.osm` since 1.3.5 (#1104): the framework-
free geolocation core lives in ``tempest-geo``, and every name here is the
same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.osm import OSM_DRIVABLE_HIGHWAYS as OSM_DRIVABLE_HIGHWAYS
from tempest_geo.osm import (
    OSM_GEOJSON_COORDINATE_DIGITS as OSM_GEOJSON_COORDINATE_DIGITS,
)
from tempest_geo.osm import OSM_GRAPH_CACHE_SIZE as OSM_GRAPH_CACHE_SIZE
from tempest_geo.osm import load_road_graph as load_road_graph
from tempest_geo.osm import road_graph_from_geojson as road_graph_from_geojson
from tempest_geo.osm import road_graph_from_osm_json as road_graph_from_osm_json
from tempest_geo.osm import road_graph_from_overpass as road_graph_from_overpass

__all__: list[str] = [
    "OSM_DRIVABLE_HIGHWAYS",
    "OSM_GEOJSON_COORDINATE_DIGITS",
    "OSM_GRAPH_CACHE_SIZE",
    "load_road_graph",
    "road_graph_from_geojson",
    "road_graph_from_osm_json",
    "road_graph_from_overpass",
]
