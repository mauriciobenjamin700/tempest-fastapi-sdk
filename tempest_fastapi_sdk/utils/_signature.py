"""Signature introspection shared by the router factories.

Re-exported from :mod:`tempest_common.introspection.signature`
(``tempest-common``). Every name below is the object defined there, not a copy.
A test that monkeypatches a module global patches
``tempest_common.introspection.signature``, the module whose code reads it.
"""

from tempest_common.introspection.signature import accepts_keyword as accepts_keyword

__all__: list[str] = [
    "accepts_keyword",
]
