"""Hybrid retrieval — dense vectors + BM25, fused with RRF.

Dense retrieval (embeddings + cosine) captures meaning but misses exact terms:
proper nouns, codes, acronyms a query shares verbatim with a chunk. Sparse BM25
nails those but ignores semantics. `HybridRetriever` runs both over the same
indexed chunks and fuses their rankings with Reciprocal Rank Fusion, so a query
like "what does BACEN do?" finds the chunk that literally says "BACEN" even
when the dense score is lukewarm.

BM25 comes from ``rank-bm25`` (pure Python, the ``[genai-rag]`` extra); the
in-memory sparse index is rebuilt on each :meth:`HybridRetriever.index` call
and suits corpora up to a few tens of thousands of chunks.

Indexing is per source: a batch replaces every chunk previously indexed for
the sources it names, so re-indexing an edited document never leaves the old
version (or a stale tail of it) in either half.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.hybrid`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.hybrid import (
    HybridRetriever as HybridRetriever,
)

__all__: list[str] = [
    "HybridRetriever",
]
