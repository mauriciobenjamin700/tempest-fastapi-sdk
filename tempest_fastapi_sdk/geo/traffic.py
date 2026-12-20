"""Anonymous traffic from fleet GPS: speed per road, k-anonymous by construction.

Re-exported from :mod:`tempest_geo.traffic` since 1.3.5 (#1104): the
framework-free geolocation core lives in ``tempest-geo``, and every name
here is the same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.traffic import DEFAULT_TRAFFIC_EVENT as DEFAULT_TRAFFIC_EVENT
from tempest_geo.traffic import DEFAULT_TRAFFIC_PRIVACY as DEFAULT_TRAFFIC_PRIVACY
from tempest_geo.traffic import (
    DEFAULT_TRAFFIC_SNAPSHOT_KEY as DEFAULT_TRAFFIC_SNAPSHOT_KEY,
)
from tempest_geo.traffic import TRAFFIC_MIN_DEVICES_FLOOR as TRAFFIC_MIN_DEVICES_FLOOR
from tempest_geo.traffic import (
    InMemoryTrafficSnapshotStore as InMemoryTrafficSnapshotStore,
)
from tempest_geo.traffic import RedisTrafficSnapshotStore as RedisTrafficSnapshotStore
from tempest_geo.traffic import TrafficAggregator as TrafficAggregator
from tempest_geo.traffic import TrafficAudienceResolver as TrafficAudienceResolver
from tempest_geo.traffic import TrafficDimensionsResolver as TrafficDimensionsResolver
from tempest_geo.traffic import TrafficEdgeSchema as TrafficEdgeSchema
from tempest_geo.traffic import TrafficPrivacy as TrafficPrivacy
from tempest_geo.traffic import TrafficSnapshotSchema as TrafficSnapshotSchema
from tempest_geo.traffic import TrafficSnapshotStore as TrafficSnapshotStore

__all__: list[str] = [
    "DEFAULT_TRAFFIC_EVENT",
    "DEFAULT_TRAFFIC_PRIVACY",
    "DEFAULT_TRAFFIC_SNAPSHOT_KEY",
    "TRAFFIC_MIN_DEVICES_FLOOR",
    "InMemoryTrafficSnapshotStore",
    "RedisTrafficSnapshotStore",
    "TrafficAggregator",
    "TrafficAudienceResolver",
    "TrafficDimensionsResolver",
    "TrafficEdgeSchema",
    "TrafficPrivacy",
    "TrafficSnapshotSchema",
    "TrafficSnapshotStore",
]
