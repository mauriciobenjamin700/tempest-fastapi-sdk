"""Cross-encoder reranking for RAG retrieval.

A bi-encoder retriever (embed query, embed chunks, cosine) is fast but coarse:
it never sees query and chunk together. A **cross-encoder** scores each
``(query, chunk)`` pair jointly and is far more precise — too slow to run over a
whole corpus, but ideal as a second stage over the top-N candidates a retriever
already narrowed down.

`Reranker` wraps an ``AutoModelForSequenceClassification`` cross-encoder (e.g.
``cross-encoder/ms-marco-MiniLM-L-6-v2``), runs on your own hardware, lazily
loads the weights, and can free VRAM when idle — same lifecycle as
:class:`~tempest_fastapi_sdk.genai.text.TextGenerator`. Needs the ``[genai]``
extra (``torch`` / ``transformers``).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.rerank`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.rerank import (
    Reranker as Reranker,
)
from tempest_agents.genai.rag.rerank import (
    SupportsRerank as SupportsRerank,
)

__all__: list[str] = [
    "Reranker",
    "SupportsRerank",
]
