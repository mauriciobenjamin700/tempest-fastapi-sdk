"""Aligning a detected face into the crop the recognizer expects.

Re-exported from :mod:`tempest_faces.geometry` (``tempest-faces``): every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_faces.geometry``, the module whose code reads it.
"""

from tempest_faces.geometry import ARCFACE_TEMPLATE as ARCFACE_TEMPLATE
from tempest_faces.geometry import FACE_SIZE as FACE_SIZE
from tempest_faces.geometry import align_face as align_face
from tempest_faces.geometry import similarity_transform as similarity_transform

__all__: list[str] = [
    "ARCFACE_TEMPLATE",
    "FACE_SIZE",
    "align_face",
    "similarity_transform",
]
