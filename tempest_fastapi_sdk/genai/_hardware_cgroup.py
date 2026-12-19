"""Container memory limits: reading the calling process's cgroup (v2 or v1).

Split out of :mod:`tempest_fastapi_sdk.genai.hardware`, which re-exports
:func:`_clamp_to_cgroup` from here and applies it to the host RAM reading.
Only the standard library is used, so the module imports without any extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._hardware_cgroup`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_FILE_KEY as _CGROUP_V1_FILE_KEY,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_FSTYPE as _CGROUP_V1_FSTYPE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_LIMIT_FILE as _CGROUP_V1_LIMIT_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_MEMORY_CONTROLLER as _CGROUP_V1_MEMORY_CONTROLLER,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_SHMEM_KEY as _CGROUP_V1_SHMEM_KEY,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_STAT_FILE as _CGROUP_V1_STAT_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_UNLIMITED_MIN as _CGROUP_V1_UNLIMITED_MIN,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V1_USAGE_FILE as _CGROUP_V1_USAGE_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_CURRENT_FILE as _CGROUP_V2_CURRENT_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_FILE_KEY as _CGROUP_V2_FILE_KEY,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_FSTYPE as _CGROUP_V2_FSTYPE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_MAX_FILE as _CGROUP_V2_MAX_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_SHMEM_KEY as _CGROUP_V2_SHMEM_KEY,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_STAT_FILE as _CGROUP_V2_STAT_FILE,
)
from tempest_agents.genai._hardware_cgroup import (
    _CGROUP_V2_UNLIMITED as _CGROUP_V2_UNLIMITED,
)
from tempest_agents.genai._hardware_cgroup import (
    _MOUNTINFO_SEPARATOR as _MOUNTINFO_SEPARATOR,
)
from tempest_agents.genai._hardware_cgroup import (
    _PROC_SELF_CGROUP_PATH as _PROC_SELF_CGROUP_PATH,
)
from tempest_agents.genai._hardware_cgroup import (
    _PROC_SELF_MOUNTINFO_PATH as _PROC_SELF_MOUNTINFO_PATH,
)
from tempest_agents.genai._hardware_cgroup import (
    _cgroup_level_memory as _cgroup_level_memory,
)
from tempest_agents.genai._hardware_cgroup import (
    _cgroup_memory_dirs as _cgroup_memory_dirs,
)
from tempest_agents.genai._hardware_cgroup import (
    _clamp_to_cgroup as _clamp_to_cgroup,
)
from tempest_agents.genai._hardware_cgroup import (
    _read_cgroup_memory as _read_cgroup_memory,
)
from tempest_agents.genai._hardware_cgroup import (
    _read_int as _read_int,
)
from tempest_agents.genai._hardware_cgroup import (
    _read_memory_stat as _read_memory_stat,
)
from tempest_agents.genai._hardware_cgroup import (
    _read_text as _read_text,
)
