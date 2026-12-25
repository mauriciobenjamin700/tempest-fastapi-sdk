"""From a fitted estimator to a directory two runtimes can consume.

Re-exported from :mod:`tempest_modelops.edge` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.edge``, the module whose code reads
it.
"""

from tempest_modelops.compact import COMPACT_SUFFIX as COMPACT_SUFFIX
from tempest_modelops.edge import BASELINE_FILENAME as BASELINE_FILENAME
from tempest_modelops.edge import MANIFEST_FILENAME as MANIFEST_FILENAME
from tempest_modelops.edge import MANIFEST_SCHEMA_VERSION as MANIFEST_SCHEMA_VERSION
from tempest_modelops.edge import ArtifactSource as ArtifactSource
from tempest_modelops.edge import EdgeManifest as EdgeManifest
from tempest_modelops.edge import EdgePackage as EdgePackage
from tempest_modelops.edge import LoadedEdgePackage as LoadedEdgePackage
from tempest_modelops.edge import ModelFile as ModelFile
from tempest_modelops.edge import ModelInput as ModelInput
from tempest_modelops.edge import ModelOutput as ModelOutput
from tempest_modelops.edge import RuntimeArtifact as RuntimeArtifact
from tempest_modelops.edge import _digest as _digest
from tempest_modelops.edge import edge_pipeline as edge_pipeline
from tempest_modelops.edge import load_edge_package as load_edge_package
from tempest_modelops.edge import read_manifest as read_manifest
from tempest_modelops.monitoring import DEFAULT_BINS as DEFAULT_BINS
from tempest_modelops.monitoring import FeatureBaseline as FeatureBaseline
from tempest_modelops.monitoring import PredictionMonitor as PredictionMonitor
from tempest_modelops.monitoring import baseline_from_samples as baseline_from_samples
from tempest_modelops.serving import (
    DEFAULT_INTRA_OP_THREADS as DEFAULT_INTRA_OP_THREADS,
)
from tempest_modelops.serving import OnnxPredictor as OnnxPredictor
from tempest_modelops.sklearn import DEFAULT_OPSET as DEFAULT_OPSET
from tempest_modelops.sklearn import ExportVerification as ExportVerification
from tempest_modelops.sklearn import TensorDtypeEnum as TensorDtypeEnum
from tempest_modelops.sklearn import export_sklearn_to_onnx as export_sklearn_to_onnx
from tempest_modelops.sklearn import verify_sklearn_onnx as verify_sklearn_onnx

__all__: list[str] = [
    "BASELINE_FILENAME",
    "MANIFEST_FILENAME",
    "MANIFEST_SCHEMA_VERSION",
    "ArtifactSource",
    "EdgeManifest",
    "EdgePackage",
    "LoadedEdgePackage",
    "ModelFile",
    "ModelInput",
    "ModelOutput",
    "RuntimeArtifact",
    "edge_pipeline",
    "load_edge_package",
    "read_manifest",
]
