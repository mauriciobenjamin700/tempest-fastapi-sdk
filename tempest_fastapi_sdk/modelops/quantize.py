"""Quantization and optimization — raw ONNX graphs and HuggingFace models.

Quantization trades numeric precision for size and speed. Which trade you
get depends entirely on which path you take, so pick deliberately:

* :func:`quantize_onnx_dynamic` — needs nothing but the model. Roughly 4x
  smaller and faster on CPU, with no calibration step.
* :func:`quantize_onnx_static` — needs representative inputs. Same size as
  dynamic, faster still, and usually more accurate on models that dynamic
  quantization degrades.
* :func:`quantize_hf_onnx` — needs a transformers ONNX export. Dynamic int8
  with the operator set and per-ISA settings that suit transformer graphs.
* :func:`optimize_hf_onnx` — needs a transformers ONNX export. Fusion only,
  so no precision is lost at ``O1``/``O2``.
* :func:`quantize_hf_bnb` — needs a GPU. Int8/int4 weights that stay in the
  PyTorch format, for generation.

**Always re-measure accuracy after quantizing.** Int8 is lossy, the loss is
model-specific, and nothing in this module can tell you whether your task
tolerates it. Benchmark the quantized artifact with
:func:`~tempest_fastapi_sdk.modelops.benchmark_onnx` and re-run your
evaluation set before shipping.

Every ONNX function here — raw graphs and transformers exports alike — needs
only the ``[modelops-onnx]`` extra. :func:`quantize_hf_bnb` needs ``[genai]``
plus ``[genai-quant]``.

**Producing the transformers export is deliberately out of scope.** Turning
an arbitrary architecture into ONNX needs a per-architecture graph
description, and the only maintained registry of those lives in HuggingFace
`optimum`, which pins ``transformers`` to an upper bound. Depending on it
would propagate that cap to every consumer of this SDK, so the export stays a
one-off build step you run in a throwaway environment::

    uvx --from "optimum[onnxruntime]" optimum-cli export onnx \\
        --model distilbert-base-uncased --task text-classification \\
        exports/distilbert

Point :func:`optimize_hf_onnx` and :func:`quantize_hf_onnx` at the directory
that command writes. Everything after the export runs on the ``onnxruntime``
this SDK already depends on, with no bound on ``transformers`` at all.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from tempest_fastapi_sdk.modelops._fs import size_mb, size_ratio
from tempest_fastapi_sdk.modelops._quantize_export import (
    _CONFIG_HEAD_KEYS as _CONFIG_HEAD_KEYS,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _CONFIG_HIDDEN_KEYS as _CONFIG_HIDDEN_KEYS,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _EXTERNAL_DATA_THRESHOLD_MB as _EXTERNAL_DATA_THRESHOLD_MB,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _copy_export_sidecars as _copy_export_sidecars,
)
from tempest_fastapi_sdk.modelops._quantize_export import _first_int as _first_int
from tempest_fastapi_sdk.modelops._quantize_export import (
    _FusionArchitecture as _FusionArchitecture,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _resolve_export_graph as _resolve_export_graph,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _resolve_fusion_architecture as _resolve_fusion_architecture,
)
from tempest_fastapi_sdk.modelops._quantize_export import (
    _use_external_data as _use_external_data,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _CALIBRATION_ATTRS as _CALIBRATION_ATTRS,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _ISA_QUANTIZATION_SPECS as _ISA_QUANTIZATION_SPECS,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _OPTIMIZATION_SPECS as _OPTIMIZATION_SPECS,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _ORT_FUSION_MODEL_TYPES as _ORT_FUSION_MODEL_TYPES,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _QUANT_FORMAT_ATTRS as _QUANT_FORMAT_ATTRS,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _QUANT_TYPE_ATTRS as _QUANT_TYPE_ATTRS,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _IsaQuantizationSpec as _IsaQuantizationSpec,
)
from tempest_fastapi_sdk.modelops._quantize_specs import (
    _OptimizationSpec as _OptimizationSpec,
)
from tempest_fastapi_sdk.modelops.schemas import (
    CalibrationMethodEnum,
    ExportResult,
    HFOptimizationLevelEnum,
    HFQuantizationTargetEnum,
    ModelFormatEnum,
    QuantizationBackendEnum,
    QuantizationFormatEnum,
    QuantizationResult,
    QuantWeightTypeEnum,
)


def _require_onnx_quantization() -> Any:
    """Import ``onnxruntime.quantization`` or raise a helpful error.

    Returns:
        Any: The ``onnxruntime.quantization`` module.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is not installed.
    """
    try:
        from onnxruntime import quantization
    except ImportError as exc:
        raise ImportError(
            "ONNX quantization requires the optional [modelops-onnx] extra "
            "(onnx + onnxruntime). Install with: "
            "pip install tempest-fastapi-sdk[modelops-onnx]",
        ) from exc
    return quantization


def _require_ort_transformers() -> Any:
    """Import ``onnxruntime.transformers.optimizer`` or raise a helpful error.

    This ships inside the ``onnxruntime`` wheel — it is the same fusion engine
    `optimum` delegates to — so the ``[modelops-onnx]`` extra is all it needs.

    Returns:
        Any: The ``onnxruntime.transformers.optimizer`` module.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is not installed.
    """
    try:
        from onnxruntime.transformers import optimizer
    except ImportError as exc:
        raise ImportError(
            "transformers graph optimization requires the optional "
            "[modelops-onnx] extra (onnx + onnxruntime). Install with: "
            "pip install tempest-fastapi-sdk[modelops-onnx]",
        ) from exc
    return optimizer


def _resolve_enum(module: Any, container: str, attribute: str, label: str) -> Any:
    """Look up an enum member on the installed onnxruntime.

    Args:
        module (Any): The ``onnxruntime.quantization`` module.
        container (str): Enum class name, e.g. ``"QuantType"``.
        attribute (str): Member name, e.g. ``"QInt4"``.
        label (str): Our own name, for the error message.

    Returns:
        Any: The enum member.

    Raises:
        ValueError: When the installed runtime is too old to have it.
    """
    enum_class = getattr(module, container)
    if not hasattr(enum_class, attribute):
        raise ValueError(
            f"{label!r} needs a newer onnxruntime: "
            f"{container} has no member {attribute}"
        )
    return getattr(enum_class, attribute)


def quantize_onnx_dynamic(
    model_path: str | Path,
    output_path: str | Path,
    *,
    weight_type: QuantWeightTypeEnum = QuantWeightTypeEnum.INT8,
    per_channel: bool = False,
    reduce_range: bool = False,
    op_types: Sequence[str] | None = None,
    nodes_to_exclude: Sequence[str] | None = None,
    extra_options: Mapping[str, Any] | None = None,
) -> QuantizationResult:
    """Quantize weights to int8 without any calibration data.

    Weights are quantized ahead of time; activation ranges are computed at
    inference. That makes this the zero-friction option — no dataset, no
    calibration pass — and it is usually the right first attempt for
    transformer and MLP-heavy models, where the win comes from the weights.

    Convolutional vision models often prefer
    :func:`quantize_onnx_static`: their cost is in activations, which this
    path leaves in float.

    Args:
        model_path (str | Path): Model to quantize.
        output_path (str | Path): Where to write the quantized model.
        weight_type (QuantWeightTypeEnum): Target weight type. ``INT8`` is the
            default; ``UINT8`` sometimes suits older ARM kernels better.
        per_channel (bool): Quantize convolution weights per output channel
            instead of per tensor. Better accuracy, slightly larger, and
            not supported by every provider.
        reduce_range (bool): Use 7 bits instead of 8. Costs accuracy, but
            avoids the int8 overflow that pre-VNNI x86 CPUs are prone to.
        op_types (Sequence[str] | None): Restrict quantization to these
            operator types. Defaults to the runtime's own selection.
        nodes_to_exclude (Sequence[str] | None): Node names to leave in
            float — the standard escape hatch for the one layer that
            collapses under int8.
        extra_options (Mapping[str, Any] | None): Passed straight through
            to ONNX Runtime.

    Returns:
        QuantizationResult: Output path plus the compression ratio.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is missing.
        FileNotFoundError: When the input does not exist.
        ValueError: When the runtime lacks the requested weight type.

    Example:

        >>> from tempest_fastapi_sdk.modelops import quantize_onnx_dynamic
        >>> result = quantize_onnx_dynamic(
        ...     "models/classify.onnx", "models/classify.int8.onnx"
        ... )
        >>> result.compression_ratio
    """
    quantization = _require_onnx_quantization()
    weight_type = QuantWeightTypeEnum(weight_type)
    source = Path(model_path)
    if not source.is_file():
        raise FileNotFoundError(f"model not found: {source}")
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    quantization.quantize_dynamic(
        str(source),
        str(destination),
        weight_type=_resolve_enum(
            quantization,
            "QuantType",
            _QUANT_TYPE_ATTRS[weight_type],
            weight_type.value,
        ),
        per_channel=per_channel,
        reduce_range=reduce_range,
        op_types_to_quantize=list(op_types) if op_types else None,
        nodes_to_exclude=list(nodes_to_exclude) if nodes_to_exclude else None,
        extra_options=dict(extra_options) if extra_options else None,
    )
    return _quantization_result(
        source,
        destination,
        backend=QuantizationBackendEnum.ONNXRUNTIME_DYNAMIC,
        weight_type=weight_type,
        per_channel=per_channel,
    )


def quantize_onnx_static(
    model_path: str | Path,
    output_path: str | Path,
    *,
    calibration_inputs: Iterable[Mapping[str, Any]],
    weight_type: QuantWeightTypeEnum = QuantWeightTypeEnum.INT8,
    activation_type: QuantWeightTypeEnum = QuantWeightTypeEnum.INT8,
    quant_format: QuantizationFormatEnum = QuantizationFormatEnum.QDQ,
    calibrate_method: CalibrationMethodEnum = CalibrationMethodEnum.MINMAX,
    per_channel: bool = False,
    op_types: Sequence[str] | None = None,
    nodes_to_exclude: Sequence[str] | None = None,
    extra_options: Mapping[str, Any] | None = None,
) -> QuantizationResult:
    """Quantize weights *and* activations using calibration samples.

    A calibration pass runs the model over real inputs to learn the range
    each activation actually occupies, then bakes those ranges in. Both the
    weight and the activation path become integer, which is what unlocks
    the fused int8 kernels — the speedup is larger than dynamic
    quantization, and so is the accuracy risk.

    The calibration data must look like production data. A few hundred
    samples drawn from the real distribution beat tens of thousands of
    synthetic ones; a range learned from noise will clip real activations.

    Args:
        model_path (str | Path): Model to quantize.
        output_path (str | Path): Where to write the quantized model.
        calibration_inputs (Iterable[Mapping[str, Any]]): Feed dicts, one
            per calibration batch, shaped exactly like the dicts you would
            pass to ``session.run``. Consumed once.
        weight_type (QuantWeightTypeEnum): Target weight type.
        activation_type (QuantWeightTypeEnum): Target activation type.
            ``UINT8`` activations are common for vision models whose
            activations are post-ReLU and therefore non-negative.
        quant_format (QuantizationFormatEnum): ``QDQ`` (portable) or
            ``QOPERATOR`` (smaller, narrower provider support).
        calibrate_method (CalibrationMethodEnum): Range-selection algorithm.
            Try ``ENTROPY`` or ``PERCENTILE`` when ``MINMAX`` loses accuracy
            — a single outlier activation stretches a min/max range until
            everything else quantizes into a handful of levels.
        per_channel (bool): Quantize convolution weights per output channel.
        op_types (Sequence[str] | None): Restrict quantization to these
            operator types.
        nodes_to_exclude (Sequence[str] | None): Node names to leave float.
        extra_options (Mapping[str, Any] | None): Passed straight through.

    Returns:
        QuantizationResult: Output path, compression ratio, and a note with
        the number of calibration batches consumed.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is missing.
        FileNotFoundError: When the input does not exist.
        ValueError: When no calibration samples were supplied.

    Example:

        >>> import numpy as np
        >>> from tempest_fastapi_sdk.modelops import quantize_onnx_static
        >>> batches = [
        ...     {"images": np.zeros((1, 3, 224, 224), dtype=np.float32)}
        ... ]
        >>> result = quantize_onnx_static(
        ...     "models/classify.onnx",
        ...     "models/classify.qdq.onnx",
        ...     calibration_inputs=batches,
        ... )
        >>> result.notes
    """
    quantization = _require_onnx_quantization()
    weight_type = QuantWeightTypeEnum(weight_type)
    activation_type = QuantWeightTypeEnum(activation_type)
    quant_format = QuantizationFormatEnum(quant_format)
    calibrate_method = CalibrationMethodEnum(calibrate_method)
    source = Path(model_path)
    if not source.is_file():
        raise FileNotFoundError(f"model not found: {source}")
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    batches = [dict(batch) for batch in calibration_inputs]
    if not batches:
        raise ValueError(
            "static quantization needs at least one calibration batch; "
            "use quantize_onnx_dynamic() when you have no representative data"
        )

    reader = _make_calibration_reader(quantization, batches)
    quantization.quantize_static(
        str(source),
        str(destination),
        calibration_data_reader=reader,
        quant_format=_resolve_enum(
            quantization,
            "QuantFormat",
            _QUANT_FORMAT_ATTRS[quant_format],
            quant_format.value,
        ),
        activation_type=_resolve_enum(
            quantization,
            "QuantType",
            _QUANT_TYPE_ATTRS[activation_type],
            activation_type.value,
        ),
        weight_type=_resolve_enum(
            quantization,
            "QuantType",
            _QUANT_TYPE_ATTRS[weight_type],
            weight_type.value,
        ),
        calibrate_method=_resolve_enum(
            quantization,
            "CalibrationMethod",
            _CALIBRATION_ATTRS[calibrate_method],
            calibrate_method.value,
        ),
        per_channel=per_channel,
        op_types_to_quantize=list(op_types) if op_types else None,
        nodes_to_exclude=list(nodes_to_exclude) if nodes_to_exclude else None,
        extra_options=dict(extra_options) if extra_options else None,
    )
    return _quantization_result(
        source,
        destination,
        backend=QuantizationBackendEnum.ONNXRUNTIME_STATIC,
        weight_type=weight_type,
        per_channel=per_channel,
        notes=[f"calibrated on {len(batches)} batch(es)"],
    )


def _make_calibration_reader(quantization: Any, batches: list[dict[str, Any]]) -> Any:
    """Wrap a list of feed dicts in ONNX Runtime's reader interface.

    Args:
        quantization (Any): The ``onnxruntime.quantization`` module.
        batches (list[dict[str, Any]]): Already-materialized feed dicts.

    Returns:
        Any: A ``CalibrationDataReader`` yielding each batch once.
    """

    class _ListCalibrationReader(quantization.CalibrationDataReader):  # type: ignore[misc]
        """Yield pre-built feed dicts to the calibrator, once each."""

        def __init__(self) -> None:
            """Start the iterator over the supplied batches."""
            self._iterator = iter(batches)

        def get_next(self) -> dict[str, Any] | None:
            """Return the next feed dict, or ``None`` when exhausted.

            Returns:
                dict[str, Any] | None: The next calibration batch.
            """
            return next(self._iterator, None)

    return _ListCalibrationReader()


def _quantization_result(
    source: Path,
    destination: Path,
    *,
    backend: QuantizationBackendEnum,
    weight_type: QuantWeightTypeEnum | None,
    per_channel: bool = False,
    notes: list[str] | None = None,
) -> QuantizationResult:
    """Build a :class:`QuantizationResult` from two paths.

    Args:
        source (Path): Input model or directory.
        destination (Path): Output model or directory.
        backend (QuantizationBackendEnum): Engine that produced it.
        weight_type (QuantWeightTypeEnum | None): Target weight type.
        per_channel (bool): Whether per-channel quantization was used.
        notes (list[str] | None): Extra caveats to surface.

    Returns:
        QuantizationResult: Populated result with the size comparison.
    """
    source_size = size_mb(source)
    output_size = size_mb(destination)
    return QuantizationResult(
        source_path=str(source),
        output_path=str(destination),
        backend=backend,
        weight_type=weight_type,
        source_size_mb=source_size,
        output_size_mb=output_size,
        compression_ratio=size_ratio(source_size, output_size),
        per_channel=per_channel,
        notes=notes or [],
    )


def optimize_hf_onnx(
    model_dir: str | Path,
    output_dir: str | Path,
    *,
    level: HFOptimizationLevelEnum = HFOptimizationLevelEnum.O2,
    for_gpu: bool = False,
    file_name: str | None = None,
    model_type: str | None = None,
    use_external_data_format: bool | None = None,
) -> ExportResult:
    """Apply ONNX Runtime's transformer fusions to an exported model.

    Unlike quantization this is **lossless in precision** at ``O1``/``O2``: it
    fuses attention, layer norm and friends into single kernels without
    changing what the graph computes. ``O3`` swaps in an approximate GELU and
    ``O4`` converts to float16, so those two do move the numbers.

    The fusion engine is ``onnxruntime.transformers``, which ships inside the
    ``onnxruntime`` wheel — no HuggingFace `optimum` involved, and therefore no
    bound on your ``transformers`` version. See this module's docstring for how
    to produce the export in the first place.

    Args:
        model_dir (str | Path): Directory an ONNX export wrote — the graph plus
            ``config.json``.
        output_dir (str | Path): Where to write the optimized model. The
            export's non-graph files are copied along.
        level (HFOptimizationLevelEnum): Optimization preset. ``O4`` requires
            ``for_gpu=True``.
        for_gpu (bool): Target GPU kernels. A model optimized for GPU is not
            portable back to CPU.
        file_name (str | None): Specific graph inside ``model_dir``. Required
            when the export holds more than one.
        model_type (str | None): Override the fusion type instead of deriving
            it from ``config.json``. Use this for an architecture the mapping
            does not cover, or to optimize a bare graph with no config beside
            it.
        use_external_data_format (bool | None): Write tensors outside the
            protobuf. ``None`` decides by size, which is what a model near the
            2 GB protobuf ceiling needs.

    Returns:
        ExportResult: The optimized directory and its size.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is missing.
        ValueError: When ``O4`` is requested without ``for_gpu``, when the
            export holds several graphs and none was named, or when the
            architecture has no fusion mapping.
        FileNotFoundError: When the export directory or its ``config.json`` is
            missing.

    Example:

        >>> from tempest_fastapi_sdk.modelops import optimize_hf_onnx
        >>> result = optimize_hf_onnx(
        ...     "exports/distilbert", "exports/distilbert-o2"
        ... )
        >>> result.output_path
    """
    optimizer = _require_ort_transformers()
    from onnxruntime.transformers.fusion_options import FusionOptions

    level = HFOptimizationLevelEnum(level)
    if level is HFOptimizationLevelEnum.O4 and not for_gpu:
        raise ValueError(
            "optimization level O4 converts the graph to float16 and is "
            "GPU-only; pass for_gpu=True or drop to O3"
        )

    source = Path(model_dir)
    graph = _resolve_export_graph(source, file_name)
    architecture = _resolve_fusion_architecture(
        source, model_type, optimizer.MODEL_TYPES
    )
    spec = _OPTIMIZATION_SPECS[level]

    options = FusionOptions(architecture.model_type)
    options.enable_gelu_approximation = spec.gelu_approximation

    optimized = optimizer.optimize_model(
        str(graph),
        architecture.model_type,
        architecture.num_heads,
        architecture.hidden_size,
        optimization_options=options,
        opt_level=spec.opt_level,
        use_gpu=for_gpu,
        only_onnxruntime=not spec.transformers_specific,
    )
    if spec.fp16:
        optimized.convert_float_to_float16(keep_io_types=True)

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    optimized.save_model_to_file(
        str(destination / graph.name),
        use_external_data_format=_use_external_data(graph, use_external_data_format),
    )
    _copy_export_sidecars(source, destination)

    source_size = size_mb(source)
    output_size = size_mb(destination)
    return ExportResult(
        source_path=str(source),
        output_path=str(destination),
        format=ModelFormatEnum.ONNX,
        source_size_mb=source_size,
        output_size_mb=output_size,
        size_ratio=size_ratio(source_size, output_size),
    )


def quantize_hf_onnx(
    model_dir: str | Path,
    output_dir: str | Path,
    *,
    target: HFQuantizationTargetEnum = HFQuantizationTargetEnum.AVX512_VNNI,
    per_channel: bool = False,
    reduce_range: bool = False,
    symmetric_weights: bool = True,
    file_name: str | None = None,
) -> QuantizationResult:
    """Dynamically quantize an exported transformers model to int8.

    Same engine as :func:`quantize_onnx_dynamic`, with the weight type and
    saturation settings that suit transformer graphs on the CPU you will
    actually deploy on, and with the export's tokenizer and config carried
    forward so the output directory stays loadable.

    Static quantization is deliberately not offered here: it needs a
    calibration dataset, and building one is a modelling decision. Export
    first, then call :func:`quantize_onnx_static` on the graph with your own
    samples.

    Args:
        model_dir (str | Path): Directory an ONNX export wrote.
        output_dir (str | Path): Where to write the quantized model.
        target (HFQuantizationTargetEnum): Instruction set to target. Choosing one
            your CPU lacks still yields a valid model, just a slow one.
        per_channel (bool): Quantize weights per output channel instead of per
            tensor. Better accuracy, slightly larger.
        reduce_range (bool): Use 7 bits instead of 8, avoiding the int8
            saturation that pre-VNNI x86 is prone to. Only ``AVX2`` and
            ``AVX512`` can saturate, so passing it for another target is an
            error rather than a silent accuracy loss.
        symmetric_weights (bool): Center the weight range on zero. On by
            default, matching ONNX Runtime.
        file_name (str | None): Specific graph inside ``model_dir``. Required
            when the export holds more than one.

    Returns:
        QuantizationResult: The quantized directory and its size ratio.

    Raises:
        ImportError: When the ``[modelops-onnx]`` extra is missing.
        ValueError: When ``reduce_range`` is set for an ISA that cannot
            saturate, or when the export holds several graphs and none was
            named.
        FileNotFoundError: When the export directory is missing.

    Example:

        >>> from tempest_fastapi_sdk.modelops import quantize_hf_onnx
        >>> result = quantize_hf_onnx(
        ...     "exports/distilbert",
        ...     "exports/distilbert-int8",
        ...     target="arm64",
        ... )
        >>> result.compression_ratio
    """
    quantization = _require_onnx_quantization()
    target = HFQuantizationTargetEnum(target)
    spec = _ISA_QUANTIZATION_SPECS[target]
    if reduce_range and not spec.tunable_reduce_range:
        raise ValueError(
            f"reduce_range has no purpose on {target.value}: its int8 "
            "accumulation does not saturate, so 7-bit weights would only cost "
            "accuracy. It applies to avx2 and avx512"
        )

    source = Path(model_dir)
    graph = _resolve_export_graph(source, file_name)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)

    quantization.quantize_dynamic(
        str(graph),
        str(destination / graph.name),
        weight_type=_resolve_enum(
            quantization,
            "QuantType",
            _QUANT_TYPE_ATTRS[spec.weight_type],
            spec.weight_type.value,
        ),
        per_channel=per_channel,
        reduce_range=reduce_range,
        extra_options={"WeightSymmetric": symmetric_weights},
    )
    _copy_export_sidecars(source, destination)

    return _quantization_result(
        source,
        destination,
        backend=QuantizationBackendEnum.ONNXRUNTIME_TRANSFORMERS,
        weight_type=spec.weight_type,
        per_channel=per_channel,
        notes=[f"targeted {target.value}"],
    )


def quantize_hf_bnb(
    model_id: str,
    output_dir: str | Path,
    *,
    bits: int = 4,
    quant_type: str = "nf4",
    compute_dtype: str = "float16",
    double_quant: bool = True,
    trust_remote_code: bool = False,
) -> QuantizationResult:
    """Load a HuggingFace model in int8/int4 and save the quantized weights.

    This is the PyTorch path, for generative models that stay in
    transformers. Unlike the ONNX routes it keeps the model runnable through
    ``AutoModelForCausalLM``, which is what
    :class:`~tempest_fastapi_sdk.genai.TextGenerator` consumes.

    Quantizing requires a CUDA GPU — bitsandbytes has no CPU kernel for the
    conversion — and the saved artifact can only be reloaded on a machine
    that also has bitsandbytes.

    Args:
        model_id (str): Hub id or local directory to load.
        output_dir (str | Path): Where to save the quantized weights.
        bits (int): ``4`` or ``8``.
        quant_type (str): 4-bit data type — ``"nf4"`` (normal-float, better
            for normally distributed weights) or ``"fp4"``. Ignored at
            8 bits.
        compute_dtype (str): Dtype the dequantized matmul runs in;
            ``"float16"`` or ``"bfloat16"``.
        double_quant (bool): Quantize the quantization constants too. Saves
            roughly another 0.4 bits per parameter for no measurable quality
            cost.
        trust_remote_code (bool): Allow executing custom modelling code from
            the Hub repository. **This runs arbitrary Python from a remote
            source** — only enable it for a repository you audited.

    Returns:
        QuantizationResult: Output directory and its size, with the source
        size left at zero because the original lives in the HuggingFace
        cache rather than at a path we were given.

    Raises:
        ImportError: When transformers, torch or bitsandbytes are missing.
        ValueError: When ``bits`` is neither 4 nor 8.

    Example:

        >>> from tempest_fastapi_sdk.modelops import quantize_hf_bnb
        >>> result = quantize_hf_bnb(
        ...     "Qwen/Qwen2.5-0.5B-Instruct", "models/qwen-int4", bits=4
        ... )
        >>> result.backend
    """
    if bits not in {4, 8}:
        raise ValueError(f"bits must be 4 or 8, got {bits}")
    torch, transformers = _require_transformers()

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    config = transformers.BitsAndBytesConfig(
        load_in_4bit=bits == 4,
        load_in_8bit=bits == 8,
        bnb_4bit_quant_type=quant_type,
        bnb_4bit_compute_dtype=getattr(torch, compute_dtype),
        bnb_4bit_use_double_quant=double_quant,
    )
    model = transformers.AutoModelForCausalLM.from_pretrained(
        model_id,
        quantization_config=config,
        device_map="auto",
        trust_remote_code=trust_remote_code,
    )
    model.save_pretrained(str(destination))
    tokenizer = transformers.AutoTokenizer.from_pretrained(
        model_id, trust_remote_code=trust_remote_code
    )
    tokenizer.save_pretrained(str(destination))

    output_size = size_mb(destination)
    return QuantizationResult(
        source_path=model_id,
        output_path=str(destination),
        backend=QuantizationBackendEnum.BITSANDBYTES,
        weight_type=(
            QuantWeightTypeEnum.INT4 if bits == 4 else QuantWeightTypeEnum.INT8
        ),
        output_size_mb=output_size,
        compression_ratio=1.0,
        notes=[
            f"{bits}-bit bitsandbytes weights",
            "source size unknown: the original lives in the HuggingFace cache",
            "reloading requires bitsandbytes on the target host",
        ],
    )


def _require_transformers() -> tuple[Any, Any]:
    """Import torch + transformers + bitsandbytes or raise a helpful error.

    Returns:
        tuple[Any, Any]: ``(torch, transformers)``.

    Raises:
        ImportError: When any of the three is missing.
    """
    try:
        import bitsandbytes  # noqa: F401
        import torch
        import transformers
    except ImportError as exc:
        raise ImportError(
            "bitsandbytes quantization requires the optional [genai] and "
            "[genai-quant] extras. Install with: "
            "pip install tempest-fastapi-sdk[genai,genai-quant]",
        ) from exc
    return torch, transformers


__all__: list[str] = [
    "optimize_hf_onnx",
    "quantize_hf_bnb",
    "quantize_hf_onnx",
    "quantize_onnx_dynamic",
    "quantize_onnx_static",
]
