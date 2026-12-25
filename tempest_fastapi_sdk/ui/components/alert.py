"""Alert: a short, colour-coded message block.

Re-exported from :mod:`tempestweb.ssr_kit.components.alert` (``tempestweb``).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches ``tempestweb.ssr_kit.components.alert``, the
module whose code reads it.
"""

from tempestweb.ssr_kit.components.alert import Alert as Alert
from tempestweb.ssr_kit.components.alert import AlertVariant as AlertVariant

__all__: list[str] = [
    "Alert",
    "AlertVariant",
]
