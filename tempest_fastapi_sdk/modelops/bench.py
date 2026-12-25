"""Latency, memory and energy benchmarking for models — and for anything.

Re-exported from :mod:`tempest_modelops.bench` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.bench``, the module whose code reads
it.
"""

from tempest_modelops.bench import DEFAULT_REPETITIONS as DEFAULT_REPETITIONS
from tempest_modelops.bench import DEFAULT_WARMUP as DEFAULT_WARMUP
from tempest_modelops.bench import _percentile as _percentile
from tempest_modelops.bench import _random_feeds as _random_feeds
from tempest_modelops.bench import _resolve_shape as _resolve_shape
from tempest_modelops.bench import benchmark as benchmark
from tempest_modelops.bench import benchmark_models as benchmark_models
from tempest_modelops.bench import benchmark_onnx as benchmark_onnx
from tempest_modelops.bench import benchmark_torch as benchmark_torch
from tempest_modelops.energy import NullPowerSampler as NullPowerSampler
from tempest_modelops.energy import PowerSampler as PowerSampler
from tempest_modelops.energy import (
    resolve_cpu_energy_sampler as resolve_cpu_energy_sampler,
)
from tempest_modelops.energy import resolve_power_sampler as resolve_power_sampler
from tempest_modelops.schemas import BenchmarkProfile as BenchmarkProfile
from tempest_modelops.schemas import BenchmarkReport as BenchmarkReport
from tempest_modelops.schemas import EnergySourceEnum as EnergySourceEnum
from tempest_modelops.schemas import RuntimeAggregate as RuntimeAggregate
from tempest_modelops.schemas import RuntimeSample as RuntimeSample
from tempest_modelops.schemas import StaticModelMetrics as StaticModelMetrics
from tempest_modelops.static import analyze_model as analyze_model
from tempest_modelops.static import analyze_torch as analyze_torch
from tempest_modelops.static import default_providers as default_providers

__all__: list[str] = [
    "DEFAULT_REPETITIONS",
    "DEFAULT_WARMUP",
    "benchmark",
    "benchmark_models",
    "benchmark_onnx",
    "benchmark_torch",
]
