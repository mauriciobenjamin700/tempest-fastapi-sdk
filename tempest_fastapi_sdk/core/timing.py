"""Time functions, blocks and whole classes, and the time spent per layer.

Re-exported from :mod:`tempest_common.metrics.timing` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.timing``, the
module whose code reads it.

:data:`layer_timings_ctx` is shared state: the access log reads the same
``ContextVar`` the timers write.
"""

from tempest_common.metrics.timing import DEFAULT_TIMING_LOGGER as DEFAULT_TIMING_LOGGER
from tempest_common.metrics.timing import ClsT as ClsT
from tempest_common.metrics.timing import F as F
from tempest_common.metrics.timing import TimedOperation as TimedOperation
from tempest_common.metrics.timing import _validate_timing_args as _validate_timing_args
from tempest_common.metrics.timing import clear_layer_timings as clear_layer_timings
from tempest_common.metrics.timing import get_layer_timings as get_layer_timings
from tempest_common.metrics.timing import instrument_layer as instrument_layer
from tempest_common.metrics.timing import layer_timings_ctx as layer_timings_ctx
from tempest_common.metrics.timing import record_layer_timing as record_layer_timing
from tempest_common.metrics.timing import start_layer_timings as start_layer_timings
from tempest_common.metrics.timing import timed as timed

__all__: list[str] = [
    "DEFAULT_TIMING_LOGGER",
    "TimedOperation",
    "clear_layer_timings",
    "get_layer_timings",
    "instrument_layer",
    "layer_timings_ctx",
    "record_layer_timing",
    "start_layer_timings",
    "timed",
]
