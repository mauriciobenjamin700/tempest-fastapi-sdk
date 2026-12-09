"""Preset tables behind the quantization and optimization helpers.

Split out of :mod:`tempest_fastapi_sdk.modelops.quantize`, which re-exports
every name here. Pure data keyed by our enums: no optional dependency is
imported, the ``onnxruntime`` attribute names are resolved by the callers.
"""

from __future__ import annotations

from dataclasses import dataclass

from tempest_fastapi_sdk.modelops.schemas import (
    CalibrationMethodEnum,
    HFOptimizationLevelEnum,
    HFQuantizationTargetEnum,
    QuantizationFormatEnum,
    QuantWeightTypeEnum,
)

_QUANT_TYPE_ATTRS: dict[QuantWeightTypeEnum, str] = {
    QuantWeightTypeEnum.INT8: "QInt8",
    QuantWeightTypeEnum.UINT8: "QUInt8",
    QuantWeightTypeEnum.INT16: "QInt16",
    QuantWeightTypeEnum.UINT16: "QUInt16",
    QuantWeightTypeEnum.INT4: "QInt4",
    QuantWeightTypeEnum.UINT4: "QUInt4",
    QuantWeightTypeEnum.FLOAT8E4M3FN: "QFLOAT8E4M3FN",
}
"""Our weight-type names mapped to ``onnxruntime.quantization.QuantType``."""

_QUANT_FORMAT_ATTRS: dict[QuantizationFormatEnum, str] = {
    QuantizationFormatEnum.QDQ: "QDQ",
    QuantizationFormatEnum.QOPERATOR: "QOperator",
}
"""Our format names mapped to ``onnxruntime.quantization.QuantFormat``."""

_CALIBRATION_ATTRS: dict[CalibrationMethodEnum, str] = {
    CalibrationMethodEnum.MINMAX: "MinMax",
    CalibrationMethodEnum.ENTROPY: "Entropy",
    CalibrationMethodEnum.PERCENTILE: "Percentile",
    CalibrationMethodEnum.DISTRIBUTION: "Distribution",
}
"""Our method names mapped to ``onnxruntime.quantization.CalibrationMethod``."""

_ORT_FUSION_MODEL_TYPES: dict[str, str] = {
    "albert": "bert",
    "bart": "bart",
    "bert": "bert",
    "big_bird": "bert",
    "bigbird_pegasus": "bart",
    "blenderbot": "bert",
    "bloom": "gpt2",
    "camembert": "bert",
    "clip": "clip",
    "codegen": "gpt2",
    "deberta": "bert",
    "deberta-v2": "bert",
    "dinov2": "vit",
    "distilbert": "bert",
    "electra": "bert",
    "gpt2": "gpt2",
    "gpt_bigcode": "gpt2",
    "gpt_neo": "gpt2",
    "gpt_neox": "gpt2",
    "gptj": "gpt2",
    "granite": "gpt2",
    "llama": "gpt2",
    "longt5": "bert",
    "m2m_100": "bart",
    "marian": "bart",
    "mbart": "bart",
    "mistral": "gpt2",
    "modernbert": "bert",
    "mpnet": "bert",
    "mt5": "bart",
    "nystromformer": "bert",
    "pegasus": "bert",
    "pix2struct": "vit",
    "roberta": "bert",
    "segformer": "vit",
    "t5": "bert",
    "vit": "vit",
    "whisper": "bart",
    "xlm-roberta": "bert",
}
"""HuggingFace ``model_type`` mapped to an ONNX Runtime fusion model type.

ONNX Runtime's fusion registry keys off its own coarser set of graph shapes,
not off HuggingFace architecture names: every BERT-shaped encoder fuses as
``"bert"``, every decoder-only stack as ``"gpt2"``, every encoder-decoder as
``"bart"``. The mapping is not derivable — ``t5`` fusing as ``"bert"`` rather
than ONNX Runtime's own ``"t5"`` is an empirical choice, not a naming rule.

Ported from `optimum`'s ``ORTConfigManager._conf``
(``optimum/onnxruntime/utils.py``), which is where that empirical knowledge
was accumulated. ``tests/modelops/test_quantize.py`` asserts every value here
still exists in the installed runtime's registry, so a rename upstream fails
the suite instead of silently falling back.

An architecture absent from this table is reported, never guessed: fusing a
graph as the wrong shape produces a model that loads and returns wrong
numbers. Pass ``model_type=`` explicitly to override.
"""


@dataclass(frozen=True)
class _OptimizationSpec:
    """One graph-optimization preset, resolved to ONNX Runtime arguments.

    Attributes:
        opt_level (int): ONNX Runtime ``opt_level`` — 1 is basic, 2 adds the
            extended graph transformations.
        transformers_specific (bool): Whether to run the transformer fusions
            on top of the runtime's own passes. Maps to the inverse of
            ``only_onnxruntime``.
        gelu_approximation (bool): Swap GELU for its tanh approximation.
            Faster, and it moves the numbers.
        fp16 (bool): Convert the graph to float16 after fusing.
    """

    opt_level: int
    transformers_specific: bool
    gelu_approximation: bool
    fp16: bool


_OPTIMIZATION_SPECS: dict[HFOptimizationLevelEnum, _OptimizationSpec] = {
    HFOptimizationLevelEnum.O1: _OptimizationSpec(
        opt_level=1,
        transformers_specific=False,
        gelu_approximation=False,
        fp16=False,
    ),
    HFOptimizationLevelEnum.O2: _OptimizationSpec(
        opt_level=2,
        transformers_specific=True,
        gelu_approximation=False,
        fp16=False,
    ),
    HFOptimizationLevelEnum.O3: _OptimizationSpec(
        opt_level=2,
        transformers_specific=True,
        gelu_approximation=True,
        fp16=False,
    ),
    HFOptimizationLevelEnum.O4: _OptimizationSpec(
        opt_level=2,
        transformers_specific=True,
        gelu_approximation=True,
        fp16=True,
    ),
}
"""The ``O1`` to ``O4`` presets.

Ported from `optimum`'s ``AutoOptimizationConfig._LEVELS``
(``optimum/onnxruntime/configuration.py``).

Note that ``O3`` and ``O4`` share ``opt_level=2`` with ``O2``: the escalation
past ``O2`` is not a deeper runtime level, it is opting into transformations
that change the computed numbers.
"""


@dataclass(frozen=True)
class _IsaQuantizationSpec:
    """Dynamic-quantization settings for one target instruction set.

    Attributes:
        weight_type (QuantWeightTypeEnum): Integer type the weights become.
        tunable_reduce_range (bool): Whether ``reduce_range`` is meaningful
            on this ISA. Only the pre-VNNI x86 targets saturate, so it is
            rejected elsewhere rather than silently costing accuracy.
    """

    weight_type: QuantWeightTypeEnum
    tunable_reduce_range: bool


_ISA_QUANTIZATION_SPECS: dict[HFQuantizationTargetEnum, _IsaQuantizationSpec] = {
    HFQuantizationTargetEnum.ARM64: _IsaQuantizationSpec(
        weight_type=QuantWeightTypeEnum.INT8,
        tunable_reduce_range=False,
    ),
    HFQuantizationTargetEnum.AVX2: _IsaQuantizationSpec(
        weight_type=QuantWeightTypeEnum.UINT8,
        tunable_reduce_range=True,
    ),
    HFQuantizationTargetEnum.AVX512: _IsaQuantizationSpec(
        weight_type=QuantWeightTypeEnum.INT8,
        tunable_reduce_range=True,
    ),
    HFQuantizationTargetEnum.AVX512_VNNI: _IsaQuantizationSpec(
        weight_type=QuantWeightTypeEnum.INT8,
        tunable_reduce_range=False,
    ),
}
"""Per-ISA weight types, ported from `optimum`'s ``AutoQuantizationConfig``.

Two things are worth knowing about this table, because both look like
mistakes and are not:

* ``AVX2`` takes **unsigned** int8 weights while the others take signed. That
  is what `optimum` selects, and it follows the kernels AVX2 actually has.
* ``reduce_range`` is exposed only on ``AVX2`` and ``AVX512``. Those lack VNNI,
  so their int8 accumulation can saturate and dropping to 7 bits avoids it.
  ARM64 and VNNI do not have the problem, and there ``reduce_range`` would be
  pure accuracy loss — so it is refused instead of accepted and ignored.

Activation types are absent on purpose: dynamic quantization derives
activation ranges at inference, so ONNX Runtime's ``quantize_dynamic`` takes
no activation dtype at all.
"""
