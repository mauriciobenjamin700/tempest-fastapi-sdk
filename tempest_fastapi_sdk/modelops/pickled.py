"""Taking a `.pkl` from the training pipeline to a browser-ready package.

Re-exported from :mod:`tempest_modelops.pickled` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.pickled``, the module whose code reads
it.
"""

from tempest_modelops.edge import ArtifactSource as ArtifactSource
from tempest_modelops.edge import EdgePackage as EdgePackage
from tempest_modelops.edge import edge_pipeline as edge_pipeline
from tempest_modelops.pickled import (
    ArtifactDigestMismatchError as ArtifactDigestMismatchError,
)
from tempest_modelops.pickled import LoadedArtifact as LoadedArtifact
from tempest_modelops.pickled import (
    edge_pipeline_from_pickle as edge_pipeline_from_pickle,
)
from tempest_modelops.pickled import load_sklearn_artifact as load_sklearn_artifact

__all__: list[str] = [
    "ArtifactDigestMismatchError",
    "LoadedArtifact",
    "edge_pipeline_from_pickle",
    "load_sklearn_artifact",
]
