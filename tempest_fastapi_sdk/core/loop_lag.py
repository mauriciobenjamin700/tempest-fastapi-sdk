"""Measure how late the event loop runs, and log what blocked it.

Re-exported from :mod:`tempest_common.metrics.loop_lag` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.loop_lag``, the
module whose code reads it.
"""

from tempest_common.metrics.loop_lag import DEFAULT_LOOP_LAG_KEY as DEFAULT_LOOP_LAG_KEY
from tempest_common.metrics.loop_lag import (
    DEFAULT_LOOP_LAG_LOGGER as DEFAULT_LOOP_LAG_LOGGER,
)
from tempest_common.metrics.loop_lag import (
    DEFAULT_MAX_STACK_CHARS as DEFAULT_MAX_STACK_CHARS,
)
from tempest_common.metrics.loop_lag import (
    DEFAULT_MAX_STACK_FRAMES as DEFAULT_MAX_STACK_FRAMES,
)
from tempest_common.metrics.loop_lag import LoopLagMonitor as LoopLagMonitor

__all__: list[str] = [
    "DEFAULT_LOOP_LAG_KEY",
    "DEFAULT_LOOP_LAG_LOGGER",
    "LoopLagMonitor",
]
