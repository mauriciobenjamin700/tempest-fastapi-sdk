"""Coalesce concurrent inference calls into batches for throughput.

On a GPU, running one item at a time wastes most of the device: batching
many items into a single forward pass is often 10-50x the throughput.
`BatchScheduler` sits in front of any async batch handler — embeddings,
generation — and merges calls that arrive close together into one batch,
transparently. Each caller still `await`s its own result.

It's model-agnostic and dependency-free (pure asyncio), so it imports and
tests without the ``[genai]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.batching`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.batching import (
    BatchScheduler as BatchScheduler,
)

__all__: list[str] = [
    "BatchScheduler",
]
