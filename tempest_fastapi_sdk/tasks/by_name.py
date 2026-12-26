"""Send a task call by its registered name over a raw TaskIQ broker.

Re-exported from :mod:`tempest_workers.tasks.by_name`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.by_name import enqueue_by_name as enqueue_by_name

__all__: list[str] = [
    "enqueue_by_name",
]
