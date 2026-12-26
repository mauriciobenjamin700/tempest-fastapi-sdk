"""Class-based message consumers — an alternative to the ``@on`` decorator.

Re-exported from :mod:`tempest_workers.queue.consumer`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.queue.consumer import Consumer as Consumer
from tempest_workers.queue.consumer import HandlerT as HandlerT
from tempest_workers.queue.consumer import MessageT as MessageT
from tempest_workers.queue.consumer import Subscription as Subscription
from tempest_workers.queue.consumer import subscribe as subscribe

__all__: list[str] = [
    "Consumer",
    "Subscription",
    "subscribe",
]
