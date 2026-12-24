"""Redaction policy that also hides CPF, CNPJ and Brazilian phones.

Re-exported from :mod:`tempest_common.br.redaction` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.br.redaction``, the
module whose code reads it.
"""

from tempest_common.br.redaction import (
    BrazilianRedactionPolicy as BrazilianRedactionPolicy,
)

__all__: list[str] = [
    "BrazilianRedactionPolicy",
]
