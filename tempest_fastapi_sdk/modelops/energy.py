"""Energy and power measurement for model benchmarks.

Re-exported from :mod:`tempest_modelops.energy` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.energy``, the module whose code reads
it.
"""

from tempest_modelops.energy import (
    DEFAULT_SAMPLE_INTERVAL_S as DEFAULT_SAMPLE_INTERVAL_S,
)
from tempest_modelops.energy import RAPL_ROOT as RAPL_ROOT
from tempest_modelops.energy import NullPowerSampler as NullPowerSampler
from tempest_modelops.energy import NvidiaSmiPowerSampler as NvidiaSmiPowerSampler
from tempest_modelops.energy import NvmlPowerSampler as NvmlPowerSampler
from tempest_modelops.energy import PowerSampler as PowerSampler
from tempest_modelops.energy import RaplEnergySampler as RaplEnergySampler
from tempest_modelops.energy import _integrate as _integrate
from tempest_modelops.energy import _ThreadedPowerSampler as _ThreadedPowerSampler
from tempest_modelops.energy import logger as logger
from tempest_modelops.energy import (
    resolve_cpu_energy_sampler as resolve_cpu_energy_sampler,
)
from tempest_modelops.energy import resolve_power_sampler as resolve_power_sampler
from tempest_modelops.schemas import EnergyReading as EnergyReading
from tempest_modelops.schemas import EnergySourceEnum as EnergySourceEnum

__all__: list[str] = [
    "DEFAULT_SAMPLE_INTERVAL_S",
    "RAPL_ROOT",
    "NullPowerSampler",
    "NvidiaSmiPowerSampler",
    "NvmlPowerSampler",
    "PowerSampler",
    "RaplEnergySampler",
    "resolve_cpu_energy_sampler",
    "resolve_power_sampler",
]
