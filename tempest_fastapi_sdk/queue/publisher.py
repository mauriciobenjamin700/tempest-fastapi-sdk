"""Class-based message publishers — the symmetric half of ``Consumer``.

Re-exported from :mod:`tempest_workers.queue.publisher`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.queue.publisher import MessageT as MessageT
from tempest_workers.queue.publisher import Publisher as Publisher

__all__: list[str] = [
    "Publisher",
]
