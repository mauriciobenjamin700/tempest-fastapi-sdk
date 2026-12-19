"""Dictionary helpers used by the SDK base schemas and models.

Re-exported from :mod:`tempest_common.utils.dict` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.utils.dict``, the module whose code
reads it.
"""

from tempest_common.utils.dict import modify_dict as modify_dict

__all__: list[str] = [
    "modify_dict",
]
