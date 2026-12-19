"""Typo-tolerant lookup over a known list of names.

Re-exported from :mod:`tempest_common.text.fuzzy` (``tempest-common``). Every
name below is the object defined there, not a copy. A test that monkeypatches a
module global patches ``tempest_common.text.fuzzy``, the module whose code
reads it.
"""

from tempest_common.text.fuzzy import FuzzyIndex as FuzzyIndex
from tempest_common.text.fuzzy import FuzzyMatch as FuzzyMatch
from tempest_common.text.fuzzy import max_edits as max_edits

__all__: list[str] = [
    "FuzzyIndex",
    "FuzzyMatch",
    "max_edits",
]
