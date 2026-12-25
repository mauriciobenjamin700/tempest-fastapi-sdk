"""Static model analysis — parameters, size, shapes and FLOPs.

Re-exported from :mod:`tempest_modelops.static` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.static``, the module whose code reads
it.
"""

from tempest_modelops._fs import size_mb as size_mb
from tempest_modelops.schemas import ModelFormatEnum as ModelFormatEnum
from tempest_modelops.schemas import StaticModelMetrics as StaticModelMetrics
from tempest_modelops.schemas import TensorSpec as TensorSpec
from tempest_modelops.static import REMOTE_PROVIDERS as REMOTE_PROVIDERS
from tempest_modelops.static import analyze_model as analyze_model
from tempest_modelops.static import analyze_onnx as analyze_onnx
from tempest_modelops.static import analyze_ort as analyze_ort
from tempest_modelops.static import analyze_torch as analyze_torch
from tempest_modelops.static import default_providers as default_providers

__all__: list[str] = [
    "REMOTE_PROVIDERS",
    "analyze_model",
    "analyze_onnx",
    "analyze_ort",
    "analyze_torch",
    "default_providers",
]
