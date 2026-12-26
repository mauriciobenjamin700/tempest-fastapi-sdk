"""Failure handling for the event path: dead letters, retry, metrics.

Re-exported from :mod:`tempest_workers.queue.reliability`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.queue.reliability import DEAD_SUFFIX as DEAD_SUFFIX
from tempest_workers.queue.reliability import DEATH_HEADERS as DEATH_HEADERS
from tempest_workers.queue.reliability import (
    DEFAULT_MAX_ATTEMPTS as DEFAULT_MAX_ATTEMPTS,
)
from tempest_workers.queue.reliability import (
    DEFAULT_REPLAY_LIMIT as DEFAULT_REPLAY_LIMIT,
)
from tempest_workers.queue.reliability import (
    DEFAULT_RETRY_DELAY_MS as DEFAULT_RETRY_DELAY_MS,
)
from tempest_workers.queue.reliability import EXPIRED_REASON as EXPIRED_REASON
from tempest_workers.queue.reliability import PUBLISHED_AT_HEADER as PUBLISHED_AT_HEADER
from tempest_workers.queue.reliability import RETRY_SUFFIX as RETRY_SUFFIX
from tempest_workers.queue.reliability import (
    ConcurrentDeliveryError as ConcurrentDeliveryError,
)
from tempest_workers.queue.reliability import ConsumerRetryPolicy as ConsumerRetryPolicy
from tempest_workers.queue.reliability import DeadLetter as DeadLetter
from tempest_workers.queue.reliability import DeadLetterSink as DeadLetterSink
from tempest_workers.queue.reliability import DeadLetterSpec as DeadLetterSpec
from tempest_workers.queue.reliability import MetricSink as MetricSink
from tempest_workers.queue.reliability import QueueMetrics as QueueMetrics
from tempest_workers.queue.reliability import QueueSpec as QueueSpec
from tempest_workers.queue.reliability import QueueTypeEnum as QueueTypeEnum
from tempest_workers.queue.reliability import RetryTopology as RetryTopology
from tempest_workers.queue.reliability import delivery_attempt as delivery_attempt
from tempest_workers.queue.reliability import (
    make_dead_letter_middleware as make_dead_letter_middleware,
)
from tempest_workers.queue.reliability import (
    outcome_for_exception as outcome_for_exception,
)
from tempest_workers.queue.reliability import replay_headers as replay_headers
from tempest_workers.queue.reliability import report_sink_failure as report_sink_failure
from tempest_workers.queue.reliability import retry_queues as retry_queues

__all__: list[str] = [
    "DEAD_SUFFIX",
    "DEATH_HEADERS",
    "DEFAULT_MAX_ATTEMPTS",
    "DEFAULT_REPLAY_LIMIT",
    "DEFAULT_RETRY_DELAY_MS",
    "EXPIRED_REASON",
    "PUBLISHED_AT_HEADER",
    "RETRY_SUFFIX",
    "ConsumerRetryPolicy",
    "QueueMetrics",
    "RetryTopology",
    "delivery_attempt",
    "make_dead_letter_middleware",
    "replay_headers",
    "retry_queues",
]
