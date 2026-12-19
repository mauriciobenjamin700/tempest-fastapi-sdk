"""Retriever — RAG over your own corpus in one object.

Ties an embedder to a :class:`VectorStore`: :meth:`index` embeds chunks
and stores them once; :meth:`search` / :meth:`retrieve` embed the query
and pull the nearest chunks — cheap, repeatable, no re-embedding of the
whole corpus per request. Pairs with :class:`~tempest_fastapi_sdk.genai.Embedder`
and any store (in-memory, pgvector, …).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.retriever`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.retriever import (
    Retriever as Retriever,
)
from tempest_agents.genai.rag.retriever import (
    SupportsEmbed as SupportsEmbed,
)
from tempest_agents.genai.rag.retriever import (
    SupportsRetrieve as SupportsRetrieve,
)
from tempest_agents.genai.rag.retriever import (
    _embed_passages as _embed_passages,
)
from tempest_agents.genai.rag.retriever import (
    _embed_query as _embed_query,
)

__all__: list[str] = [
    "Retriever",
    "SupportsEmbed",
    "SupportsRetrieve",
]
