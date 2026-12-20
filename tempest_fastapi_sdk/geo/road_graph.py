"""Road network for map-matching, traffic and road inference — pure Python.

Re-exported from :mod:`tempest_geo.road_graph` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.road_graph import ROAD_GRID_CELL_M as ROAD_GRID_CELL_M
from tempest_geo.road_graph import RoadCandidate as RoadCandidate
from tempest_geo.road_graph import RoadEdge as RoadEdge
from tempest_geo.road_graph import RoadGraph as RoadGraph

__all__: list[str] = [
    "ROAD_GRID_CELL_M",
    "RoadCandidate",
    "RoadEdge",
    "RoadGraph",
]
