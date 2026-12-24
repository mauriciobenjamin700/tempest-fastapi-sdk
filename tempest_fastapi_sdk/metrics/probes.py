"""Timed samples of the machine, one process and a Redis server.

Re-exported from :mod:`tempest_common.metrics.probes` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.metrics.probes``, the
module whose code reads it.

Importing it imports ``psutil`` when the ``[metrics]`` extra is installed, so
:mod:`tempest_fastapi_sdk.metrics` loads it on first access.
"""

from tempest_common.metrics.probes import (
    DEFAULT_HOST_INTERVAL_SECONDS as DEFAULT_HOST_INTERVAL_SECONDS,
)
from tempest_common.metrics.probes import (
    DEFAULT_PROCESS_INTERVAL_SECONDS as DEFAULT_PROCESS_INTERVAL_SECONDS,
)
from tempest_common.metrics.probes import (
    DEFAULT_REDIS_INFO_FIELDS as DEFAULT_REDIS_INFO_FIELDS,
)
from tempest_common.metrics.probes import (
    DEFAULT_REDIS_INFO_INTERVAL_SECONDS as DEFAULT_REDIS_INFO_INTERVAL_SECONDS,
)
from tempest_common.metrics.probes import HOST_CPU_KEY as HOST_CPU_KEY
from tempest_common.metrics.probes import HOST_DISK_KEY as HOST_DISK_KEY
from tempest_common.metrics.probes import HOST_MEMORY_KEY as HOST_MEMORY_KEY
from tempest_common.metrics.probes import PROCESS_CPU_KEY as PROCESS_CPU_KEY
from tempest_common.metrics.probes import PROCESS_RSS_KEY as PROCESS_RSS_KEY
from tempest_common.metrics.probes import HostResourceProbe as HostResourceProbe
from tempest_common.metrics.probes import ProcessResourceProbe as ProcessResourceProbe
from tempest_common.metrics.probes import RedisInfoClient as RedisInfoClient
from tempest_common.metrics.probes import RedisInfoFieldEnum as RedisInfoFieldEnum
from tempest_common.metrics.probes import RedisInfoProbe as RedisInfoProbe
from tempest_common.metrics.probes import logger as logger

__all__: list[str] = [
    "DEFAULT_HOST_INTERVAL_SECONDS",
    "DEFAULT_PROCESS_INTERVAL_SECONDS",
    "DEFAULT_REDIS_INFO_FIELDS",
    "DEFAULT_REDIS_INFO_INTERVAL_SECONDS",
    "HOST_CPU_KEY",
    "HOST_DISK_KEY",
    "HOST_MEMORY_KEY",
    "PROCESS_CPU_KEY",
    "PROCESS_RSS_KEY",
    "HostResourceProbe",
    "ProcessResourceProbe",
    "RedisInfoClient",
    "RedisInfoFieldEnum",
    "RedisInfoProbe",
]
