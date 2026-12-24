"""Latency and gauge aggregation in Redis, shared by every worker process.

Re-exported from :mod:`tempest_common.metrics.redis_latency` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.redis_latency``, the
module whose code reads it.
"""

from tempest_common.metrics.redis_latency import (
    DEFAULT_GAUGE_HISTORY_MAX_SAMPLES as DEFAULT_GAUGE_HISTORY_MAX_SAMPLES,
)
from tempest_common.metrics.redis_latency import (
    LatencyRedisClient as LatencyRedisClient,
)
from tempest_common.metrics.redis_latency import RedisLatencyStore as RedisLatencyStore

__all__: list[str] = [
    "DEFAULT_GAUGE_HISTORY_MAX_SAMPLES",
    "LatencyRedisClient",
    "RedisLatencyStore",
]
