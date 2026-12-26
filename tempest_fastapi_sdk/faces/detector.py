"""Finding faces and their landmarks with SCRFD, on ONNX Runtime.

Re-exported from :mod:`tempest_faces.detector` (``tempest-faces``): every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_faces.detector``, the module whose code reads it.
"""

from tempest_faces.detector import ANCHORS_PER_LOCATION as ANCHORS_PER_LOCATION
from tempest_faces.detector import DEFAULT_NMS_THRESHOLD as DEFAULT_NMS_THRESHOLD
from tempest_faces.detector import DEFAULT_SCORE_THRESHOLD as DEFAULT_SCORE_THRESHOLD
from tempest_faces.detector import DETECT_SIZE as DETECT_SIZE
from tempest_faces.detector import MIN_DETECT_PIXELS as MIN_DETECT_PIXELS
from tempest_faces.detector import STRIDES as STRIDES
from tempest_faces.detector import TIGHT_CROP_MARGIN as TIGHT_CROP_MARGIN
from tempest_faces.detector import FaceDetector as FaceDetector
from tempest_faces.detector import _anchor_centers as _anchor_centers
from tempest_faces.detector import _distance_to_box as _distance_to_box
from tempest_faces.detector import _distance_to_landmarks as _distance_to_landmarks
from tempest_faces.detector import _non_max_suppression as _non_max_suppression
from tempest_faces.detector import _prepare as _prepare

__all__: list[str] = [
    "ANCHORS_PER_LOCATION",
    "DEFAULT_NMS_THRESHOLD",
    "DEFAULT_SCORE_THRESHOLD",
    "DETECT_SIZE",
    "MIN_DETECT_PIXELS",
    "STRIDES",
    "TIGHT_CROP_MARGIN",
    "FaceDetector",
]
