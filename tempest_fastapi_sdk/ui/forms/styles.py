"""A ready stylesheet for generated forms, written with the typed CSS API.

Re-exported from :mod:`tempestweb.ssr_kit.forms.styles` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.forms.styles``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.forms.styles import form_stylesheet as form_stylesheet

__all__: list[str] = [
    "form_stylesheet",
]
