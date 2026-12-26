"""Typed results from the face pipeline.

Re-exported from :mod:`tempest_faces.schemas` (``tempest-faces``): every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_faces.schemas``, the module whose code reads it.
"""

from tempest_faces.schemas import BoundingBox as BoundingBox
from tempest_faces.schemas import DetectedFace as DetectedFace
from tempest_faces.schemas import FaceMatch as FaceMatch

__all__: list[str] = [
    "BoundingBox",
    "DetectedFace",
    "FaceMatch",
]
