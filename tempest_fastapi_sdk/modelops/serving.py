"""Running an exported model on the device that has to run it.

Re-exported from :mod:`tempest_modelops.serving` (``tempest-modelops``): every
name below is the object defined there, not a copy. A test that monkeypatches
a module global patches ``tempest_modelops.serving``, the module whose code reads
it.
"""

from tempest_modelops.serving import (
    DEFAULT_INTRA_OP_THREADS as DEFAULT_INTRA_OP_THREADS,
)
from tempest_modelops.serving import OnnxPredictor as OnnxPredictor
from tempest_modelops.serving import Prediction as Prediction
from tempest_modelops.serving import PredictorInfo as PredictorInfo
from tempest_modelops.serving import logger as logger

__all__: list[str] = [
    "DEFAULT_INTRA_OP_THREADS",
    "OnnxPredictor",
    "Prediction",
    "PredictorInfo",
]
