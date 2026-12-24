"""Flatten a nested payload into a form body (``a[b][0]=c``).

Re-exported from :mod:`tempest_common.http.forms` (``tempest-common``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempest_common.http.forms``,
the module whose code reads it.
"""

from tempest_common.http.forms import form_encode as form_encode

__all__: list[str] = [
    "form_encode",
]
