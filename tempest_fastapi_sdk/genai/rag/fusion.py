"""Reciprocal Rank Fusion — merge several ranked lists into one.

RRF combines rankings from different retrievers (dense, BM25, …) without
needing their scores on a common scale: each item's fused score is the sum of
``1 / (k + rank)`` across the lists it appears in. A small ``k`` (default 60,
the value from the original RRF paper) damps the weight of low ranks. Pure and
dependency-free.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.fusion`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.fusion import (
    reciprocal_rank_fusion as reciprocal_rank_fusion,
)

__all__: list[str] = [
    "reciprocal_rank_fusion",
]
