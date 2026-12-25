"""A ready stylesheet for the bundled components.

Re-exported from :mod:`tempestweb.ssr_kit.components.styles` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.styles``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.styles import (
    component_stylesheet as component_stylesheet,
)

__all__: list[str] = [
    "component_stylesheet",
]
