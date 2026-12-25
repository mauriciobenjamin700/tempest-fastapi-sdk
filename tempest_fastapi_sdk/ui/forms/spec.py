"""The data model of a generated form: what to render, before rendering.

Re-exported from :mod:`tempestweb.ssr_kit.forms.spec` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.forms.spec``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.forms.spec import Control as Control
from tempestweb.ssr_kit.forms.spec import FieldSpec as FieldSpec
from tempestweb.ssr_kit.forms.spec import FormClasses as FormClasses
from tempestweb.ssr_kit.forms.spec import FormSpec as FormSpec
from tempestweb.ssr_kit.forms.spec import SelectOption as SelectOption

__all__: list[str] = [
    "Control",
    "FieldSpec",
    "FormClasses",
    "FormSpec",
    "SelectOption",
]
