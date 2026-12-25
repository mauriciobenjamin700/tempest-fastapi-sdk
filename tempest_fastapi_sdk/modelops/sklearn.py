"""Take a scikit-learn model to something an edge device can run.

Re-exported from :mod:`tempest_modelops.sklearn` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.sklearn``, the module whose code reads
it.
"""

from tempest_modelops.sklearn import (
    BINARY_TREE_FIXED_IN_ONNXRUNTIME as BINARY_TREE_FIXED_IN_ONNXRUNTIME,
)
from tempest_modelops.sklearn import DEFAULT_OPSET as DEFAULT_OPSET
from tempest_modelops.sklearn import EdgeBundle as EdgeBundle
from tempest_modelops.sklearn import EdgeStage as EdgeStage
from tempest_modelops.sklearn import ExportVerification as ExportVerification
from tempest_modelops.sklearn import SklearnExport as SklearnExport
from tempest_modelops.sklearn import TensorDtypeEnum as TensorDtypeEnum
from tempest_modelops.sklearn import _onnxruntime_version as _onnxruntime_version
from tempest_modelops.sklearn import _require_skl2onnx as _require_skl2onnx
from tempest_modelops.sklearn import edge_bundle as edge_bundle
from tempest_modelops.sklearn import export_sklearn_to_onnx as export_sklearn_to_onnx
from tempest_modelops.sklearn import uses_ml_domain as uses_ml_domain
from tempest_modelops.sklearn import verify_sklearn_onnx as verify_sklearn_onnx

__all__: list[str] = [
    "BINARY_TREE_FIXED_IN_ONNXRUNTIME",
    "DEFAULT_OPSET",
    "EdgeBundle",
    "EdgeStage",
    "ExportVerification",
    "SklearnExport",
    "TensorDtypeEnum",
    "edge_bundle",
    "export_sklearn_to_onnx",
    "verify_sklearn_onnx",
]
