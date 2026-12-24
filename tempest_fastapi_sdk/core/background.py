"""Background work inside the event loop, with no broker.

Re-exported from :mod:`tempest_common.lifecycle.background`
(``tempest-common``). Every name below is the object defined there, not a copy.
What they log comes from the logger ``tempest_common.lifecycle``.
"""

from tempest_common.lifecycle.background import run_periodically as run_periodically
from tempest_common.lifecycle.background import spawn_background as spawn_background

__all__: list[str] = [
    "run_periodically",
    "spawn_background",
]
