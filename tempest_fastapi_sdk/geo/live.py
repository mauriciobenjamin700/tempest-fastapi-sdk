"""Live position: receive, throttle, keep the latest and deliver to an audience.

Re-exported from :mod:`tempest_geo.live` since 1.3.5 (#1104): the framework-
free geolocation core lives in ``tempest-geo``, and every name here is the
same object as there, so a ``lru_cache``, a module table or an
``isinstance`` check is shared, never copied.
"""

from tempest_geo.live import (
    DEFAULT_LIVE_POSITION_CLEARED_EVENT as DEFAULT_LIVE_POSITION_CLEARED_EVENT,
)
from tempest_geo.live import DEFAULT_LIVE_POSITION_EVENT as DEFAULT_LIVE_POSITION_EVENT
from tempest_geo.live import (
    DEFAULT_LIVE_POSITION_INTERVAL_SECONDS as DEFAULT_LIVE_POSITION_INTERVAL_SECONDS,
)
from tempest_geo.live import (
    DEFAULT_LIVE_POSITION_KEY_PREFIX as DEFAULT_LIVE_POSITION_KEY_PREFIX,
)
from tempest_geo.live import (
    DEFAULT_LIVE_POSITION_MIN_DISTANCE_M as DEFAULT_LIVE_POSITION_MIN_DISTANCE_M,
)
from tempest_geo.live import (
    DEFAULT_LIVE_POSITION_TTL_SECONDS as DEFAULT_LIVE_POSITION_TTL_SECONDS,
)
from tempest_geo.live import (
    LIVE_POSITION_MAX_CLOCK_SKEW as LIVE_POSITION_MAX_CLOCK_SKEW,
)
from tempest_geo.live import AudienceResolver as AudienceResolver
from tempest_geo.live import EtaTargetsResolver as EtaTargetsResolver
from tempest_geo.live import LiveEtaSchema as LiveEtaSchema
from tempest_geo.live import LivePositionEventSchema as LivePositionEventSchema
from tempest_geo.live import LivePositionSchema as LivePositionSchema
from tempest_geo.live import LivePositionStore as LivePositionStore

__all__: list[str] = [
    "DEFAULT_LIVE_POSITION_CLEARED_EVENT",
    "DEFAULT_LIVE_POSITION_EVENT",
    "DEFAULT_LIVE_POSITION_INTERVAL_SECONDS",
    "DEFAULT_LIVE_POSITION_KEY_PREFIX",
    "DEFAULT_LIVE_POSITION_MIN_DISTANCE_M",
    "DEFAULT_LIVE_POSITION_TTL_SECONDS",
    "LIVE_POSITION_MAX_CLOCK_SKEW",
    "AudienceResolver",
    "EtaTargetsResolver",
    "LiveEtaSchema",
    "LivePositionEventSchema",
    "LivePositionSchema",
    "LivePositionStore",
]
