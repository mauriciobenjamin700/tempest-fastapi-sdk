"""PEP 562 loader shared by the lazy subpackage ``__init__`` files.

Re-exported from :mod:`tempest_common.lazy` (``tempest-common``). Every name
below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.lazy``, the module whose code reads it.
"""

from tempest_common.lazy import load_lazy_attribute as load_lazy_attribute

__all__: list[str] = [
    "load_lazy_attribute",
]
