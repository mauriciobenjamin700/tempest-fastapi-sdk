"""Turn a Pydantic schema into form field specifications.

Re-exported from :mod:`tempestweb.ssr_kit.forms.introspect` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.forms.introspect``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.forms.introspect import (
    UnsupportedFieldError as UnsupportedFieldError,
)
from tempestweb.ssr_kit.forms.introspect import fields_for as fields_for
from tempestweb.ssr_kit.forms.introspect import form_spec_for as form_spec_for

__all__: list[str] = [
    "UnsupportedFieldError",
    "fields_for",
    "form_spec_for",
]
