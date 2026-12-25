"""NavBar: the primary navigation of a server-rendered application.

Re-exported from :mod:`tempestweb.ssr_kit.components.nav` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.nav``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.nav import NavBar as NavBar
from tempestweb.ssr_kit.components.nav import NavItem as NavItem

__all__: list[str] = [
    "NavBar",
    "NavItem",
]
