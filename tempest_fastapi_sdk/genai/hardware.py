"""Will this machine run that model? Hardware probing + capacity checks.

Loading a model that doesn't fit ends in an OOM crash minutes into the
download. This module answers *before* you commit: it probes the host
(:func:`probe_hardware`), estimates a model's memory footprint from its
parameter count and precision (:func:`estimate_model_bytes`), and reports
whether the two are compatible (:func:`can_run`, :func:`recommend`).

Every dependency is optional and lazily used: ``psutil`` for RAM/CPU,
``torch`` for CUDA/MPS detection, ``pynvml`` (``nvidia-ml-py``, in the
``[metrics]`` extra) for per-GPU name and memory, ``huggingface_hub`` to read
a model's parameter count without downloading its weights. Missing pieces degrade
gracefully (no torch → ``has_cuda=False``), so the module imports without
the ``[genai]`` extra — you only need it installed to probe real GPUs.

RAM is the one reading the planner cannot do without on CPU and MPS. On
Linux (WSL and containers included) it is read from ``/proc/meminfo`` when
``psutil`` is absent, so no extra is needed there. On other platforms without
``psutil`` the probe reports ``ram_measured=False`` and the capacity checks
answer "could not measure" instead of "does not fit"; ``psutil`` ships in the
``[metrics]`` extra, not in ``[genai]``.

Both RAM sources report the host's memory, even inside a container. On Linux
the probe then reads the memory limit of the process's cgroup (v2 or v1) and,
when it is below the host's RAM, reports the limit instead and sets
``ram_cgroup_limited=True``, so ``docker run --memory=512m`` is planned as
512 MiB and not as the host's RAM.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.hardware`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.hardware import (
    _ram_unmeasured_reason as _ram_unmeasured_reason,
)
from tempest_agents.genai.hardware import (
    bytes_per_param as bytes_per_param,
)
from tempest_agents.genai.hardware import (
    can_run as can_run,
)
from tempest_agents.genai.hardware import (
    estimate_model_bytes as estimate_model_bytes,
)
from tempest_agents.genai.hardware import (
    fetch_num_params as fetch_num_params,
)
from tempest_agents.genai.hardware import (
    probe_hardware as probe_hardware,
)
from tempest_agents.genai.hardware import (
    recommend as recommend,
)

__all__: list[str] = [
    "bytes_per_param",
    "can_run",
    "estimate_model_bytes",
    "fetch_num_params",
    "probe_hardware",
    "recommend",
]
