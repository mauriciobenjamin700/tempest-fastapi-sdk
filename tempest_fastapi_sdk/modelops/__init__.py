"""Model ops — export, quantize and benchmark the models a service serves.

Three jobs that always travel together, because you cannot honestly do one
without the others: you quantize to make a model cheaper, you benchmark to
find out whether it actually got cheaper, and you export to the format the
target device runs.

    from tempest_fastapi_sdk.modelops import (
        benchmark_onnx,
        export_onnx_to_ort,
        quantize_onnx_dynamic,
    )

    quantized = quantize_onnx_dynamic("m.onnx", "m.int8.onnx")
    profile = benchmark_onnx("m.int8.onnx", n_repetitions=50)
    mobile = export_onnx_to_ort("m.int8.onnx", "dist/", target_platform="arm")

The framework-free core lives in ``tempest-modelops``
(:mod:`tempest_modelops`): every name below is the same object there, so a
script or a Django project can use that package alone. The FastAPI router
stays here.

Two extras, so you install only the weight you need:

* ``[modelops]`` — psutil + nvidia-ml-py. Enough for :func:`benchmark` over
  any callable, with CPU/RAM/GPU/energy measurement.
* ``[modelops-onnx]`` — adds onnx + onnxruntime: static analysis, ONNX
  benchmarking, ``.onnx`` to ``.ort`` conversion, graph optimization, and
  quantization of both raw graphs and transformers exports.

This module itself imports with neither. Every heavy dependency is resolved
inside the function that needs it, and its absence raises an ``ImportError``
naming the extra to install.

There is no HuggingFace ONNX *export* here, on purpose. The only maintained
per-architecture export registry lives in `optimum`, which caps
``transformers`` to an upper bound that would propagate to every consumer of
this SDK. Run it as a build step in a throwaway environment instead::

    uvx --from "optimum[onnxruntime]" optimum-cli export onnx \\
        --model distilbert-base-uncased --task text-classification \\
        exports/distilbert

then point :func:`optimize_hf_onnx` and :func:`quantize_hf_onnx` at that
directory. Both run on ``onnxruntime``'s own transformers tooling, so nothing
here constrains your ``transformers`` version.
"""

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.modelops.bench import (
    DEFAULT_REPETITIONS as DEFAULT_REPETITIONS,
)
from tempest_fastapi_sdk.modelops.bench import DEFAULT_WARMUP as DEFAULT_WARMUP
from tempest_fastapi_sdk.modelops.bench import benchmark as benchmark
from tempest_fastapi_sdk.modelops.bench import (
    benchmark_models as benchmark_models,
)
from tempest_fastapi_sdk.modelops.bench import benchmark_onnx as benchmark_onnx
from tempest_fastapi_sdk.modelops.bench import benchmark_torch as benchmark_torch
from tempest_fastapi_sdk.modelops.compact import (
    COMPACT_SCHEMA_VERSION as COMPACT_SCHEMA_VERSION,
)
from tempest_fastapi_sdk.modelops.compact import COMPACT_SUFFIX as COMPACT_SUFFIX
from tempest_fastapi_sdk.modelops.compact import CompactExport as CompactExport
from tempest_fastapi_sdk.modelops.compact import CompactKindEnum as CompactKindEnum
from tempest_fastapi_sdk.modelops.compact import CompactTaskEnum as CompactTaskEnum
from tempest_fastapi_sdk.modelops.compact import (
    UnsupportedEstimatorError as UnsupportedEstimatorError,
)
from tempest_fastapi_sdk.modelops.compact import (
    export_sklearn_to_compact as export_sklearn_to_compact,
)
from tempest_fastapi_sdk.modelops.compact import predict_compact as predict_compact
from tempest_fastapi_sdk.modelops.compact import read_compact as read_compact
from tempest_fastapi_sdk.modelops.edge import (
    BASELINE_FILENAME as BASELINE_FILENAME,
)
from tempest_fastapi_sdk.modelops.edge import MANIFEST_FILENAME as MANIFEST_FILENAME
from tempest_fastapi_sdk.modelops.edge import (
    MANIFEST_SCHEMA_VERSION as MANIFEST_SCHEMA_VERSION,
)
from tempest_fastapi_sdk.modelops.edge import ArtifactSource as ArtifactSource
from tempest_fastapi_sdk.modelops.edge import EdgeManifest as EdgeManifest
from tempest_fastapi_sdk.modelops.edge import EdgePackage as EdgePackage
from tempest_fastapi_sdk.modelops.edge import (
    LoadedEdgePackage as LoadedEdgePackage,
)
from tempest_fastapi_sdk.modelops.edge import ModelFile as ModelFile
from tempest_fastapi_sdk.modelops.edge import ModelInput as ModelInput
from tempest_fastapi_sdk.modelops.edge import ModelOutput as ModelOutput
from tempest_fastapi_sdk.modelops.edge import RuntimeArtifact as RuntimeArtifact
from tempest_fastapi_sdk.modelops.edge import edge_pipeline as edge_pipeline
from tempest_fastapi_sdk.modelops.edge import (
    load_edge_package as load_edge_package,
)
from tempest_fastapi_sdk.modelops.edge import read_manifest as read_manifest
from tempest_fastapi_sdk.modelops.energy import (
    DEFAULT_SAMPLE_INTERVAL_S as DEFAULT_SAMPLE_INTERVAL_S,
)
from tempest_fastapi_sdk.modelops.energy import RAPL_ROOT as RAPL_ROOT
from tempest_fastapi_sdk.modelops.energy import (
    NullPowerSampler as NullPowerSampler,
)
from tempest_fastapi_sdk.modelops.energy import (
    NvidiaSmiPowerSampler as NvidiaSmiPowerSampler,
)
from tempest_fastapi_sdk.modelops.energy import (
    NvmlPowerSampler as NvmlPowerSampler,
)
from tempest_fastapi_sdk.modelops.energy import PowerSampler as PowerSampler
from tempest_fastapi_sdk.modelops.energy import (
    RaplEnergySampler as RaplEnergySampler,
)
from tempest_fastapi_sdk.modelops.energy import (
    resolve_cpu_energy_sampler as resolve_cpu_energy_sampler,
)
from tempest_fastapi_sdk.modelops.energy import (
    resolve_power_sampler as resolve_power_sampler,
)
from tempest_fastapi_sdk.modelops.export import (
    ORT_CONFIG_SUFFIXES as ORT_CONFIG_SUFFIXES,
)
from tempest_fastapi_sdk.modelops.export import (
    export_onnx_to_ort as export_onnx_to_ort,
)
from tempest_fastapi_sdk.modelops.export import (
    export_torch_to_onnx as export_torch_to_onnx,
)
from tempest_fastapi_sdk.modelops.export import (
    optimize_onnx_graph as optimize_onnx_graph,
)
from tempest_fastapi_sdk.modelops.monitoring import DEFAULT_BINS as DEFAULT_BINS
from tempest_fastapi_sdk.modelops.monitoring import (
    DEFAULT_WINDOW_ROWS as DEFAULT_WINDOW_ROWS,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    MAX_TRACKED_LABELS as MAX_TRACKED_LABELS,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    MIN_ROWS_FOR_DRIFT as MIN_ROWS_FOR_DRIFT,
)
from tempest_fastapi_sdk.modelops.monitoring import OTHER_LABEL as OTHER_LABEL
from tempest_fastapi_sdk.modelops.monitoring import PSI_MODERATE as PSI_MODERATE
from tempest_fastapi_sdk.modelops.monitoring import (
    PSI_SIGNIFICANT as PSI_SIGNIFICANT,
)
from tempest_fastapi_sdk.modelops.monitoring import DriftReport as DriftReport
from tempest_fastapi_sdk.modelops.monitoring import DriftVerdictEnum as DriftVerdictEnum
from tempest_fastapi_sdk.modelops.monitoring import FeatureBaseline as FeatureBaseline
from tempest_fastapi_sdk.modelops.monitoring import FeatureBins as FeatureBins
from tempest_fastapi_sdk.modelops.monitoring import FeatureDrift as FeatureDrift
from tempest_fastapi_sdk.modelops.monitoring import LatencyReport as LatencyReport
from tempest_fastapi_sdk.modelops.monitoring import (
    MonitoringReport as MonitoringReport,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    PredictionDistribution as PredictionDistribution,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    PredictionMetrics as PredictionMetrics,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    PredictionMonitor as PredictionMonitor,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    baseline_from_samples as baseline_from_samples,
)
from tempest_fastapi_sdk.modelops.monitoring import (
    population_stability_index as population_stability_index,
)
from tempest_fastapi_sdk.modelops.pickled import (
    ArtifactDigestMismatchError as ArtifactDigestMismatchError,
)
from tempest_fastapi_sdk.modelops.pickled import LoadedArtifact as LoadedArtifact
from tempest_fastapi_sdk.modelops.pickled import (
    edge_pipeline_from_pickle as edge_pipeline_from_pickle,
)
from tempest_fastapi_sdk.modelops.pickled import (
    load_sklearn_artifact as load_sklearn_artifact,
)
from tempest_fastapi_sdk.modelops.protocols import HasValues as HasValues
from tempest_fastapi_sdk.modelops.protocols import (
    SklearnEstimator as SklearnEstimator,
)
from tempest_fastapi_sdk.modelops.protocols import (
    SupportsAvailableProviders as SupportsAvailableProviders,
)
from tempest_fastapi_sdk.modelops.protocols import TabularInput as TabularInput
from tempest_fastapi_sdk.modelops.protocols import (
    TorchExampleInput as TorchExampleInput,
)
from tempest_fastapi_sdk.modelops.quantize import (
    optimize_hf_onnx as optimize_hf_onnx,
)
from tempest_fastapi_sdk.modelops.quantize import (
    quantize_hf_bnb as quantize_hf_bnb,
)
from tempest_fastapi_sdk.modelops.quantize import (
    quantize_hf_onnx as quantize_hf_onnx,
)
from tempest_fastapi_sdk.modelops.quantize import (
    quantize_onnx_dynamic as quantize_onnx_dynamic,
)
from tempest_fastapi_sdk.modelops.quantize import (
    quantize_onnx_static as quantize_onnx_static,
)
from tempest_fastapi_sdk.modelops.ranking import (
    DEFAULT_COST_WEIGHTS as DEFAULT_COST_WEIGHTS,
)
from tempest_fastapi_sdk.modelops.ranking import (
    composite_scores as composite_scores,
)
from tempest_fastapi_sdk.modelops.ranking import pareto_points as pareto_points
from tempest_fastapi_sdk.modelops.ranking import rank as rank
from tempest_fastapi_sdk.modelops.router import (
    DEFAULT_MAX_PREDICT_ROWS as DEFAULT_MAX_PREDICT_ROWS,
)
from tempest_fastapi_sdk.modelops.router import (
    PredictRequestSchema as PredictRequestSchema,
)
from tempest_fastapi_sdk.modelops.router import (
    PredictResponseSchema as PredictResponseSchema,
)
from tempest_fastapi_sdk.modelops.router import (
    RegistryModelSource as RegistryModelSource,
)
from tempest_fastapi_sdk.modelops.router import (
    make_prediction_router as make_prediction_router,
)
from tempest_fastapi_sdk.modelops.schemas import (
    BenchmarkProfile as BenchmarkProfile,
)
from tempest_fastapi_sdk.modelops.schemas import BenchmarkReport as BenchmarkReport
from tempest_fastapi_sdk.modelops.schemas import (
    CalibrationMethodEnum as CalibrationMethodEnum,
)
from tempest_fastapi_sdk.modelops.schemas import EnergyReading as EnergyReading
from tempest_fastapi_sdk.modelops.schemas import EnergySourceEnum as EnergySourceEnum
from tempest_fastapi_sdk.modelops.schemas import ExportResult as ExportResult
from tempest_fastapi_sdk.modelops.schemas import (
    GraphOptimizationLevelEnum as GraphOptimizationLevelEnum,
)
from tempest_fastapi_sdk.modelops.schemas import (
    HFOptimizationLevelEnum as HFOptimizationLevelEnum,
)
from tempest_fastapi_sdk.modelops.schemas import (
    HFQuantizationTargetEnum as HFQuantizationTargetEnum,
)
from tempest_fastapi_sdk.modelops.schemas import ModelFormatEnum as ModelFormatEnum
from tempest_fastapi_sdk.modelops.schemas import (
    OrtOptimizationStyleEnum as OrtOptimizationStyleEnum,
)
from tempest_fastapi_sdk.modelops.schemas import ParetoPoint as ParetoPoint
from tempest_fastapi_sdk.modelops.schemas import (
    QuantizationBackendEnum as QuantizationBackendEnum,
)
from tempest_fastapi_sdk.modelops.schemas import (
    QuantizationFormatEnum as QuantizationFormatEnum,
)
from tempest_fastapi_sdk.modelops.schemas import (
    QuantizationResult as QuantizationResult,
)
from tempest_fastapi_sdk.modelops.schemas import (
    QuantWeightTypeEnum as QuantWeightTypeEnum,
)
from tempest_fastapi_sdk.modelops.schemas import (
    RuntimeAggregate as RuntimeAggregate,
)
from tempest_fastapi_sdk.modelops.schemas import RuntimeSample as RuntimeSample
from tempest_fastapi_sdk.modelops.schemas import (
    StaticModelMetrics as StaticModelMetrics,
)
from tempest_fastapi_sdk.modelops.schemas import TensorSpec as TensorSpec
from tempest_fastapi_sdk.modelops.serving import (
    DEFAULT_INTRA_OP_THREADS as DEFAULT_INTRA_OP_THREADS,
)
from tempest_fastapi_sdk.modelops.serving import OnnxPredictor as OnnxPredictor
from tempest_fastapi_sdk.modelops.serving import Prediction as Prediction
from tempest_fastapi_sdk.modelops.serving import PredictorInfo as PredictorInfo
from tempest_fastapi_sdk.modelops.sklearn import (
    BINARY_TREE_FIXED_IN_ONNXRUNTIME as BINARY_TREE_FIXED_IN_ONNXRUNTIME,
)
from tempest_fastapi_sdk.modelops.sklearn import DEFAULT_OPSET as DEFAULT_OPSET
from tempest_fastapi_sdk.modelops.sklearn import EdgeBundle as EdgeBundle
from tempest_fastapi_sdk.modelops.sklearn import EdgeStage as EdgeStage
from tempest_fastapi_sdk.modelops.sklearn import (
    ExportVerification as ExportVerification,
)
from tempest_fastapi_sdk.modelops.sklearn import SklearnExport as SklearnExport
from tempest_fastapi_sdk.modelops.sklearn import TensorDtypeEnum as TensorDtypeEnum
from tempest_fastapi_sdk.modelops.sklearn import edge_bundle as edge_bundle
from tempest_fastapi_sdk.modelops.sklearn import (
    export_sklearn_to_onnx as export_sklearn_to_onnx,
)
from tempest_fastapi_sdk.modelops.sklearn import uses_ml_domain as uses_ml_domain
from tempest_fastapi_sdk.modelops.sklearn import (
    verify_sklearn_onnx as verify_sklearn_onnx,
)
from tempest_fastapi_sdk.modelops.static import (
    REMOTE_PROVIDERS as REMOTE_PROVIDERS,
)
from tempest_fastapi_sdk.modelops.static import analyze_model as analyze_model
from tempest_fastapi_sdk.modelops.static import analyze_onnx as analyze_onnx
from tempest_fastapi_sdk.modelops.static import analyze_ort as analyze_ort
from tempest_fastapi_sdk.modelops.static import analyze_torch as analyze_torch
from tempest_fastapi_sdk.modelops.static import (
    default_providers as default_providers,
)

if TYPE_CHECKING:
    from tempest_fastapi_sdk.modelops.compose import (
        fuse_detect_classify as fuse_detect_classify,
    )

_LAZY_EXPORTS: frozenset[str] = frozenset({"fuse_detect_classify"})


def __getattr__(name: str) -> Any:
    """Lazily resolve the graph-composition surface.

    Kept out of the eager imports above because it is the only part of
    :mod:`modelops` whose dependency (``onnx``, via
    ``ort-vision-sdk[compose]``) is not already required by
    ``[modelops-onnx]``.

    Args:
        name (str): The attribute requested.

    Returns:
        Any: The :mod:`tempest_fastapi_sdk.modelops.compose` symbol when
        ``name`` is one of :data:`_LAZY_EXPORTS`.

    Raises:
        AttributeError: For any other attribute name.
    """
    if name in _LAZY_EXPORTS:
        from tempest_fastapi_sdk.modelops import compose

        return getattr(compose, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__: list[str] = [
    "BASELINE_FILENAME",
    "BINARY_TREE_FIXED_IN_ONNXRUNTIME",
    "COMPACT_SCHEMA_VERSION",
    "COMPACT_SUFFIX",
    "DEFAULT_BINS",
    "DEFAULT_COST_WEIGHTS",
    "DEFAULT_INTRA_OP_THREADS",
    "DEFAULT_MAX_PREDICT_ROWS",
    "DEFAULT_OPSET",
    "DEFAULT_REPETITIONS",
    "DEFAULT_SAMPLE_INTERVAL_S",
    "DEFAULT_WARMUP",
    "DEFAULT_WINDOW_ROWS",
    "MANIFEST_FILENAME",
    "MANIFEST_SCHEMA_VERSION",
    "MAX_TRACKED_LABELS",
    "MIN_ROWS_FOR_DRIFT",
    "ORT_CONFIG_SUFFIXES",
    "OTHER_LABEL",
    "PSI_MODERATE",
    "PSI_SIGNIFICANT",
    "RAPL_ROOT",
    "REMOTE_PROVIDERS",
    "ArtifactDigestMismatchError",
    "ArtifactSource",
    "BenchmarkProfile",
    "BenchmarkReport",
    "CalibrationMethodEnum",
    "CompactExport",
    "CompactKindEnum",
    "CompactTaskEnum",
    "DriftReport",
    "DriftVerdictEnum",
    "EdgeBundle",
    "EdgeManifest",
    "EdgePackage",
    "EdgeStage",
    "EnergyReading",
    "EnergySourceEnum",
    "ExportResult",
    "ExportVerification",
    "FeatureBaseline",
    "FeatureBins",
    "FeatureDrift",
    "GraphOptimizationLevelEnum",
    "HFOptimizationLevelEnum",
    "HFQuantizationTargetEnum",
    "HasValues",
    "LatencyReport",
    "LoadedArtifact",
    "LoadedEdgePackage",
    "ModelFile",
    "ModelFormatEnum",
    "ModelInput",
    "ModelOutput",
    "MonitoringReport",
    "NullPowerSampler",
    "NvidiaSmiPowerSampler",
    "NvmlPowerSampler",
    "OnnxPredictor",
    "OrtOptimizationStyleEnum",
    "ParetoPoint",
    "PowerSampler",
    "PredictRequestSchema",
    "PredictResponseSchema",
    "Prediction",
    "PredictionDistribution",
    "PredictionMetrics",
    "PredictionMonitor",
    "PredictorInfo",
    "QuantWeightTypeEnum",
    "QuantizationBackendEnum",
    "QuantizationFormatEnum",
    "QuantizationResult",
    "RaplEnergySampler",
    "RegistryModelSource",
    "RuntimeAggregate",
    "RuntimeArtifact",
    "RuntimeSample",
    "SklearnEstimator",
    "SklearnExport",
    "StaticModelMetrics",
    "SupportsAvailableProviders",
    "TabularInput",
    "TensorDtypeEnum",
    "TensorSpec",
    "TorchExampleInput",
    "UnsupportedEstimatorError",
    "analyze_model",
    "analyze_onnx",
    "analyze_ort",
    "analyze_torch",
    "baseline_from_samples",
    "benchmark",
    "benchmark_models",
    "benchmark_onnx",
    "benchmark_torch",
    "composite_scores",
    "default_providers",
    "edge_bundle",
    "edge_pipeline",
    "edge_pipeline_from_pickle",
    "export_onnx_to_ort",
    "export_sklearn_to_compact",
    "export_sklearn_to_onnx",
    "export_torch_to_onnx",
    "fuse_detect_classify",
    "load_edge_package",
    "load_sklearn_artifact",
    "make_prediction_router",
    "optimize_hf_onnx",
    "optimize_onnx_graph",
    "pareto_points",
    "population_stability_index",
    "predict_compact",
    "quantize_hf_bnb",
    "quantize_hf_onnx",
    "quantize_onnx_dynamic",
    "quantize_onnx_static",
    "rank",
    "read_compact",
    "read_manifest",
    "resolve_cpu_energy_sampler",
    "resolve_power_sampler",
    "uses_ml_domain",
    "verify_sklearn_onnx",
]
