"""Roads the base map lacks, inferred from anonymous fleet density.

Re-exported from :mod:`tempest_geo.road_inference` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.road_inference import (
    DEFAULT_DENSITY_BLOCK_CELLS as DEFAULT_DENSITY_BLOCK_CELLS,
)
from tempest_geo.road_inference import DEFAULT_DENSITY_CELL_M as DEFAULT_DENSITY_CELL_M
from tempest_geo.road_inference import (
    DEFAULT_DENSITY_EPOCH_SECONDS as DEFAULT_DENSITY_EPOCH_SECONDS,
)
from tempest_geo.road_inference import DEFAULT_OFF_ROAD_M as DEFAULT_OFF_ROAD_M
from tempest_geo.road_inference import Cell as Cell
from tempest_geo.road_inference import OffRoadDensity as OffRoadDensity
from tempest_geo.road_inference import RoadCandidateSchema as RoadCandidateSchema
from tempest_geo.road_inference import infer_road_candidates as infer_road_candidates
from tempest_geo.road_inference import (
    road_candidates_geojson as road_candidates_geojson,
)

__all__: list[str] = [
    "DEFAULT_DENSITY_BLOCK_CELLS",
    "DEFAULT_DENSITY_CELL_M",
    "DEFAULT_DENSITY_EPOCH_SECONDS",
    "DEFAULT_OFF_ROAD_M",
    "Cell",
    "OffRoadDensity",
    "RoadCandidateSchema",
    "infer_road_candidates",
    "road_candidates_geojson",
]
