"""Remove dead consumers from the Redis Streams group of a task queue.

Re-exported from :mod:`tempest_workers.tasks.consumer_cleanup`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.consumer_cleanup import (
    DEFAULT_CONSUMER_CLEANUP_INTERVAL as DEFAULT_CONSUMER_CLEANUP_INTERVAL,
)
from tempest_workers.tasks.consumer_cleanup import (
    DEFAULT_STALE_CONSUMER_IDLE as DEFAULT_STALE_CONSUMER_IDLE,
)
from tempest_workers.tasks.consumer_cleanup import (
    StaleConsumerCleaner as StaleConsumerCleaner,
)

__all__: list[str] = [
    "DEFAULT_CONSUMER_CLEANUP_INTERVAL",
    "DEFAULT_STALE_CONSUMER_IDLE",
    "StaleConsumerCleaner",
]
