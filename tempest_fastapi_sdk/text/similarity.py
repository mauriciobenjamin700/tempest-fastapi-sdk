"""Edit distance, similarity ratio and trigrams.

Re-exported from :mod:`tempest_common.text.similarity` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.text.similarity``, the
module whose code reads it.
"""

from tempest_common.text.similarity import levenshtein as levenshtein
from tempest_common.text.similarity import similarity as similarity
from tempest_common.text.similarity import trigrams as trigrams

__all__: list[str] = [
    "levenshtein",
    "similarity",
    "trigrams",
]
