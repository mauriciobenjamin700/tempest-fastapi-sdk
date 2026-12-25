"""Render a :class:`FormSpec` into a typed widget tree.

Re-exported from :mod:`tempestweb.ssr_kit.forms.render` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.forms.render``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.forms.render import form_for as form_for
from tempestweb.ssr_kit.forms.render import render_field as render_field
from tempestweb.ssr_kit.forms.render import render_form as render_form

__all__: list[str] = [
    "form_for",
    "render_field",
    "render_form",
]
