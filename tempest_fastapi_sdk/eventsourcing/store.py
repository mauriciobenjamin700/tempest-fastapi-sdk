"""The :class:`EventStore` protocol both backends implement.

Re-exported from :mod:`tempest_common.eventsourcing.store`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.eventsourcing.store``, the module whose code reads it.
"""

from tempest_common.eventsourcing.store import EventStore as EventStore

__all__: list[str] = [
    "EventStore",
]
