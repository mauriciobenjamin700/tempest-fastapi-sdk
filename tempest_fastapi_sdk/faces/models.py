"""The ONNX models the face pipeline runs, and fetching them.

Re-exported from :mod:`tempest_faces.models` (``tempest-faces``): every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_faces.models``, the module whose code reads it.
"""

from tempest_faces.models import LARGE_PACK as LARGE_PACK
from tempest_faces.models import LIGHT_PACK as LIGHT_PACK
from tempest_faces.models import PACKS as PACKS
from tempest_faces.models import FaceModelPack as FaceModelPack
from tempest_faces.models import default_cache_dir as default_cache_dir
from tempest_faces.models import default_pack as default_pack
from tempest_faces.models import ensure_models as ensure_models
from tempest_faces.models import register_pack as register_pack
from tempest_faces.models import resolve_pack as resolve_pack

__all__: list[str] = [
    "LARGE_PACK",
    "LIGHT_PACK",
    "PACKS",
    "FaceModelPack",
    "default_cache_dir",
    "default_pack",
    "ensure_models",
    "register_pack",
    "resolve_pack",
]
