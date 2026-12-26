"""Turning a face into a comparable vector, and comparing them.

Re-exported from :mod:`tempest_faces.recognizer` (``tempest-faces``): every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_faces.recognizer``, the module whose code reads it.
"""

from tempest_faces.recognizer import DEFAULT_MATCH_THRESHOLD as DEFAULT_MATCH_THRESHOLD
from tempest_faces.recognizer import MIN_FACE_PIXELS as MIN_FACE_PIXELS
from tempest_faces.recognizer import FaceRecognizer as FaceRecognizer
from tempest_faces.recognizer import compare_faces as compare_faces

__all__: list[str] = [
    "DEFAULT_MATCH_THRESHOLD",
    "MIN_FACE_PIXELS",
    "FaceRecognizer",
    "compare_faces",
]
