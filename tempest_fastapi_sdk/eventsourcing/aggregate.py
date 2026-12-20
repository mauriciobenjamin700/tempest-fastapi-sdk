"""A thin aggregate base and the repository that loads and saves it.

Re-exported from :mod:`tempest_common.eventsourcing.aggregate`
(``tempest-common`` 0.4.0, #1104).
Every name below is the object defined there, not a copy. A test that
monkeypatches a module global patches
``tempest_common.eventsourcing.aggregate``, the module whose code reads it.
"""

from tempest_common.eventsourcing.aggregate import Aggregate as Aggregate
from tempest_common.eventsourcing.aggregate import (
    AggregateRepository as AggregateRepository,
)

__all__: list[str] = [
    "Aggregate",
    "AggregateRepository",
]
