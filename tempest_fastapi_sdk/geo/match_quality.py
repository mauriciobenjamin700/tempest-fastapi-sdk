"""Quality of the map-matching on the real fleet, published only in aggregate.

Re-exported from :mod:`tempest_geo.match_quality` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.match_quality import (
    DEFAULT_MATCH_QUALITY_WINDOW_SECONDS as DEFAULT_MATCH_QUALITY_WINDOW_SECONDS,
)
from tempest_geo.match_quality import (
    MATCH_QUALITY_MAX_DIMENSIONS as MATCH_QUALITY_MAX_DIMENSIONS,
)
from tempest_geo.match_quality import (
    MATCH_QUALITY_REFERENCE_BRAZIL_OSM as MATCH_QUALITY_REFERENCE_BRAZIL_OSM,
)
from tempest_geo.match_quality import (
    MATCH_QUALITY_REFERENCE_KUBICKA as MATCH_QUALITY_REFERENCE_KUBICKA,
)
from tempest_geo.match_quality import (
    MATCH_QUALITY_REFERENCES as MATCH_QUALITY_REFERENCES,
)
from tempest_geo.match_quality import PARALLEL_MAX_DEG as PARALLEL_MAX_DEG
from tempest_geo.match_quality import PARALLEL_MIN_OFFSET_M as PARALLEL_MIN_OFFSET_M
from tempest_geo.match_quality import (
    SAMPLING_INTERVAL_BUCKETS_S as SAMPLING_INTERVAL_BUCKETS_S,
)
from tempest_geo.match_quality import SNAP_DISTANCE_BUCKETS_M as SNAP_DISTANCE_BUCKETS_M
from tempest_geo.match_quality import STRAIGHT_HALF_M as STRAIGHT_HALF_M
from tempest_geo.match_quality import STRAIGHT_MAX_TURN_DEG as STRAIGHT_MAX_TURN_DEG
from tempest_geo.match_quality import UNKNOWN_DIMENSION_VALUE as UNKNOWN_DIMENSION_VALUE
from tempest_geo.match_quality import MatchQualityCellSchema as MatchQualityCellSchema
from tempest_geo.match_quality import (
    MatchQualityIndicatorsSchema as MatchQualityIndicatorsSchema,
)
from tempest_geo.match_quality import MatchQualityOptions as MatchQualityOptions
from tempest_geo.match_quality import (
    MatchQualityReferenceSchema as MatchQualityReferenceSchema,
)
from tempest_geo.match_quality import (
    MatchQualityReportSchema as MatchQualityReportSchema,
)
from tempest_geo.match_quality import (
    MatchQualitySnapshotSchema as MatchQualitySnapshotSchema,
)
from tempest_geo.match_quality import MatchQualityTracker as MatchQualityTracker
from tempest_geo.match_quality import QualityHistogram as QualityHistogram
from tempest_geo.match_quality import QualityTrackPoint as QualityTrackPoint

__all__: list[str] = [
    "DEFAULT_MATCH_QUALITY_WINDOW_SECONDS",
    "MATCH_QUALITY_MAX_DIMENSIONS",
    "MATCH_QUALITY_REFERENCES",
    "MATCH_QUALITY_REFERENCE_BRAZIL_OSM",
    "MATCH_QUALITY_REFERENCE_KUBICKA",
    "PARALLEL_MAX_DEG",
    "PARALLEL_MIN_OFFSET_M",
    "SAMPLING_INTERVAL_BUCKETS_S",
    "SNAP_DISTANCE_BUCKETS_M",
    "STRAIGHT_HALF_M",
    "STRAIGHT_MAX_TURN_DEG",
    "UNKNOWN_DIMENSION_VALUE",
    "MatchQualityCellSchema",
    "MatchQualityIndicatorsSchema",
    "MatchQualityOptions",
    "MatchQualityReferenceSchema",
    "MatchQualityReportSchema",
    "MatchQualitySnapshotSchema",
    "MatchQualityTracker",
    "QualityHistogram",
    "QualityTrackPoint",
]
