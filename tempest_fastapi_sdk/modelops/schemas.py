"""Typed schemas and enums for the model-ops module.

Re-exported from :mod:`tempest_modelops.schemas` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.schemas``, the module whose code reads
it.
"""

from tempest_modelops.schemas import BenchmarkProfile as BenchmarkProfile
from tempest_modelops.schemas import BenchmarkReport as BenchmarkReport
from tempest_modelops.schemas import CalibrationMethodEnum as CalibrationMethodEnum
from tempest_modelops.schemas import EnergyReading as EnergyReading
from tempest_modelops.schemas import EnergySourceEnum as EnergySourceEnum
from tempest_modelops.schemas import ExportResult as ExportResult
from tempest_modelops.schemas import (
    GraphOptimizationLevelEnum as GraphOptimizationLevelEnum,
)
from tempest_modelops.schemas import HFOptimizationLevelEnum as HFOptimizationLevelEnum
from tempest_modelops.schemas import (
    HFQuantizationTargetEnum as HFQuantizationTargetEnum,
)
from tempest_modelops.schemas import ModelFormatEnum as ModelFormatEnum
from tempest_modelops.schemas import (
    OrtOptimizationStyleEnum as OrtOptimizationStyleEnum,
)
from tempest_modelops.schemas import ParetoPoint as ParetoPoint
from tempest_modelops.schemas import QuantizationBackendEnum as QuantizationBackendEnum
from tempest_modelops.schemas import QuantizationFormatEnum as QuantizationFormatEnum
from tempest_modelops.schemas import QuantizationResult as QuantizationResult
from tempest_modelops.schemas import QuantWeightTypeEnum as QuantWeightTypeEnum
from tempest_modelops.schemas import RuntimeAggregate as RuntimeAggregate
from tempest_modelops.schemas import RuntimeSample as RuntimeSample
from tempest_modelops.schemas import StaticModelMetrics as StaticModelMetrics
from tempest_modelops.schemas import TensorSpec as TensorSpec

__all__: list[str] = [
    "BenchmarkProfile",
    "BenchmarkReport",
    "CalibrationMethodEnum",
    "EnergyReading",
    "EnergySourceEnum",
    "ExportResult",
    "GraphOptimizationLevelEnum",
    "HFOptimizationLevelEnum",
    "HFQuantizationTargetEnum",
    "ModelFormatEnum",
    "OrtOptimizationStyleEnum",
    "ParetoPoint",
    "QuantWeightTypeEnum",
    "QuantizationBackendEnum",
    "QuantizationFormatEnum",
    "QuantizationResult",
    "RuntimeAggregate",
    "RuntimeSample",
    "StaticModelMetrics",
    "TensorSpec",
]
