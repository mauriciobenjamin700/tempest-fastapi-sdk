"""Trace and request-id propagation across the queue.

Re-exported from :mod:`tempest_workers.queue.tracing`
(``tempest-workers``). Every name below is the defined there, not a copy. A test that monkeypatches a module global patches
that module, whose code reads it.
"""

from tempest_workers.queue.tracing import MESSAGING_SYSTEM as MESSAGING_SYSTEM
from tempest_workers.queue.tracing import REQUEST_ID_HEADER as REQUEST_ID_HEADER
from tempest_workers.queue.tracing import TRACEPARENT_HEADER as TRACEPARENT_HEADER
from tempest_workers.queue.tracing import clear_request_id as clear_request_id
from tempest_workers.queue.tracing import consume_span as consume_span
from tempest_workers.queue.tracing import extract_context as extract_context
from tempest_workers.queue.tracing import get_request_id as get_request_id
from tempest_workers.queue.tracing import inject_context as inject_context
from tempest_workers.queue.tracing import (
    make_tracing_middleware as make_tracing_middleware,
)
from tempest_workers.queue.tracing import set_request_id as set_request_id

__all__: list[str] = [
    "MESSAGING_SYSTEM",
    "REQUEST_ID_HEADER",
    "TRACEPARENT_HEADER",
    "consume_span",
    "extract_context",
    "inject_context",
    "make_tracing_middleware",
]
