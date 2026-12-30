"""Product metrics in Redis: daily counts, unique visitors and funnels.

Re-exported from :mod:`tempest_common.metrics.product` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.product``, the
module whose code reads it.
"""

from tempest_common.metrics.product import (
    DEFAULT_PRODUCT_RETENTION_DAYS as DEFAULT_PRODUCT_RETENTION_DAYS,
)
from tempest_common.metrics.product import (
    MAX_PRODUCT_RETENTION_DAYS as MAX_PRODUCT_RETENTION_DAYS,
)
from tempest_common.metrics.product import DailyCount as DailyCount
from tempest_common.metrics.product import DailySeries as DailySeries
from tempest_common.metrics.product import FunnelStep as FunnelStep
from tempest_common.metrics.product import ProductMetrics as ProductMetrics
from tempest_common.metrics.product import (
    ProductMetricsBatch as ProductMetricsBatch,
)

__all__: list[str] = [
    "DEFAULT_PRODUCT_RETENTION_DAYS",
    "MAX_PRODUCT_RETENTION_DAYS",
    "DailyCount",
    "DailySeries",
    "FunnelStep",
    "ProductMetrics",
    "ProductMetricsBatch",
]
