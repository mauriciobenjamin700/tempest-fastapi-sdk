"""Map-matching: put a GPS trace on the roads it drove — HMM + Viterbi.

Re-exported from :mod:`tempest_geo.map_matching` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.map_matching import ROAD_MATCH_DEFAULTS as ROAD_MATCH_DEFAULTS
from tempest_geo.map_matching import MatchedFix as MatchedFix
from tempest_geo.map_matching import MatchedRoute as MatchedRoute
from tempest_geo.map_matching import RoadMatchOptions as RoadMatchOptions
from tempest_geo.map_matching import RoadMatchResult as RoadMatchResult
from tempest_geo.map_matching import RoadTraversal as RoadTraversal
from tempest_geo.map_matching import match_to_roads as match_to_roads

__all__: list[str] = [
    "ROAD_MATCH_DEFAULTS",
    "MatchedFix",
    "MatchedRoute",
    "RoadMatchOptions",
    "RoadMatchResult",
    "RoadTraversal",
    "match_to_roads",
]
