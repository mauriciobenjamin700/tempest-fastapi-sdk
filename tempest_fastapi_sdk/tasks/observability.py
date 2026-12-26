"""Reliability + observability for :class:`~tempest_fastapi_sdk.tasks.TaskQueue`.

Re-exported from :mod:`tempest_workers.tasks.observability`
(``tempest-workers``). Every name below is the object defined there, not
a copy. A test that monkeypatches a module global patches that module, whose
code reads it.
"""

from tempest_workers.tasks.observability import ENQUEUED_AT_LABEL as ENQUEUED_AT_LABEL
from tempest_workers.tasks.observability import (
    SCHEDULED_FOR_LABEL as SCHEDULED_FOR_LABEL,
)
from tempest_workers.tasks.observability import DeadLetter as DeadLetter
from tempest_workers.tasks.observability import DeadLetterSink as DeadLetterSink
from tempest_workers.tasks.observability import RetryLabelsDict as RetryLabelsDict
from tempest_workers.tasks.observability import RetryPolicy as RetryPolicy
from tempest_workers.tasks.observability import TaskMetrics as TaskMetrics
from tempest_workers.tasks.observability import (
    make_dead_letter_middleware as make_dead_letter_middleware,
)
from tempest_workers.tasks.observability import (
    make_registered_labels_middleware as make_registered_labels_middleware,
)

__all__: list[str] = [
    "ENQUEUED_AT_LABEL",
    "SCHEDULED_FOR_LABEL",
    "DeadLetter",
    "DeadLetterSink",
    "RetryLabelsDict",
    "RetryPolicy",
    "TaskMetrics",
    "make_dead_letter_middleware",
    "make_registered_labels_middleware",
]
