"""Shell: the chrome every page shares — header, main region, footer.

Re-exported from :mod:`tempestweb.ssr_kit.layout.shell` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.layout.shell``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.layout.shell import Shell as Shell
from tempestweb.ssr_kit.layout.shell import ShellWidth as ShellWidth

__all__: list[str] = [
    "Shell",
    "ShellWidth",
]
