"""Canonical text form and tokenization.

Re-exported from :mod:`tempest_common.text.normalize` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.text.normalize``, the
module whose code reads it.
"""

from tempest_common.text.normalize import Token as Token
from tempest_common.text.normalize import normalize_text as normalize_text
from tempest_common.text.normalize import strip_accents as strip_accents
from tempest_common.text.normalize import tokenize as tokenize

__all__: list[str] = [
    "Token",
    "normalize_text",
    "strip_accents",
    "tokenize",
]
