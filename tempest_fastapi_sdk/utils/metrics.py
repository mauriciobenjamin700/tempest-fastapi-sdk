"""CPU, memory, disk, GPU and process readings of the host.

Re-exported from :mod:`tempest_common.metrics.system` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.system``, the
module whose code reads it.

Reading needs the ``[metrics]`` extra; importing does not.
"""

from tempest_common.metrics.system import CPUMetrics as CPUMetrics
from tempest_common.metrics.system import CPUMetricsDict as CPUMetricsDict
from tempest_common.metrics.system import DiskMetrics as DiskMetrics
from tempest_common.metrics.system import DiskMetricsDict as DiskMetricsDict
from tempest_common.metrics.system import GPUMetrics as GPUMetrics
from tempest_common.metrics.system import GPUMetricsDict as GPUMetricsDict
from tempest_common.metrics.system import MemoryMetrics as MemoryMetrics
from tempest_common.metrics.system import MemoryMetricsDict as MemoryMetricsDict
from tempest_common.metrics.system import MetricsUtils as MetricsUtils
from tempest_common.metrics.system import ProcessMetrics as ProcessMetrics
from tempest_common.metrics.system import ProcessMetricsDict as ProcessMetricsDict
from tempest_common.metrics.system import SystemMetrics as SystemMetrics
from tempest_common.metrics.system import SystemMetricsDict as SystemMetricsDict
from tempest_common.metrics.system import logger as logger

__all__: list[str] = [
    "CPUMetrics",
    "CPUMetricsDict",
    "DiskMetrics",
    "DiskMetricsDict",
    "GPUMetrics",
    "GPUMetricsDict",
    "MemoryMetrics",
    "MemoryMetricsDict",
    "MetricsUtils",
    "ProcessMetrics",
    "ProcessMetricsDict",
    "SystemMetrics",
    "SystemMetricsDict",
]
