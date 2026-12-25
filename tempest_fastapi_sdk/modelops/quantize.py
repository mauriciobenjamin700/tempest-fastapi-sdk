"""Quantization and optimization — raw ONNX graphs and HuggingFace models.

Re-exported from :mod:`tempest_modelops.quantize` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.quantize``, the module whose code reads
it.
"""

from tempest_modelops._fs import size_mb as size_mb
from tempest_modelops._fs import size_ratio as size_ratio
from tempest_modelops.quantize import _CALIBRATION_ATTRS as _CALIBRATION_ATTRS
from tempest_modelops.quantize import _ISA_QUANTIZATION_SPECS as _ISA_QUANTIZATION_SPECS
from tempest_modelops.quantize import _OPTIMIZATION_SPECS as _OPTIMIZATION_SPECS
from tempest_modelops.quantize import _ORT_FUSION_MODEL_TYPES as _ORT_FUSION_MODEL_TYPES
from tempest_modelops.quantize import _QUANT_FORMAT_ATTRS as _QUANT_FORMAT_ATTRS
from tempest_modelops.quantize import _QUANT_TYPE_ATTRS as _QUANT_TYPE_ATTRS
from tempest_modelops.quantize import _resolve_enum as _resolve_enum
from tempest_modelops.quantize import optimize_hf_onnx as optimize_hf_onnx
from tempest_modelops.quantize import quantize_hf_bnb as quantize_hf_bnb
from tempest_modelops.quantize import quantize_hf_onnx as quantize_hf_onnx
from tempest_modelops.quantize import quantize_onnx_dynamic as quantize_onnx_dynamic
from tempest_modelops.quantize import quantize_onnx_static as quantize_onnx_static
from tempest_modelops.schemas import CalibrationMethodEnum as CalibrationMethodEnum
from tempest_modelops.schemas import ExportResult as ExportResult
from tempest_modelops.schemas import HFOptimizationLevelEnum as HFOptimizationLevelEnum
from tempest_modelops.schemas import (
    HFQuantizationTargetEnum as HFQuantizationTargetEnum,
)
from tempest_modelops.schemas import ModelFormatEnum as ModelFormatEnum
from tempest_modelops.schemas import QuantizationBackendEnum as QuantizationBackendEnum
from tempest_modelops.schemas import QuantizationFormatEnum as QuantizationFormatEnum
from tempest_modelops.schemas import QuantizationResult as QuantizationResult
from tempest_modelops.schemas import QuantWeightTypeEnum as QuantWeightTypeEnum

__all__: list[str] = [
    "optimize_hf_onnx",
    "quantize_hf_bnb",
    "quantize_hf_onnx",
    "quantize_onnx_dynamic",
    "quantize_onnx_static",
]
