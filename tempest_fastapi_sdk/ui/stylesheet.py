"""One call for the whole default look: tokens, reset, forms, components.

Re-exported from :mod:`tempestweb.ssr_kit.stylesheet` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.stylesheet``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.stylesheet import app_stylesheet as app_stylesheet

__all__: list[str] = [
    "app_stylesheet",
]
