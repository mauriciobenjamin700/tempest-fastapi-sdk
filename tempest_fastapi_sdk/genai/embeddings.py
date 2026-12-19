"""Local text embeddings over HuggingFace transformers.

`Embedder` loads an embedding model once and turns text into vectors on
your own hardware — for semantic search, RAG retrieval, clustering. It
batches, caches per-text vectors (optional), resolves device/precision
automatically and frees memory when idle, mirroring
:class:`~tempest_fastapi_sdk.genai.TextGenerator`.

``torch`` / ``transformers`` import lazily, so the module and its cache
helper import without the ``[genai]`` extra.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.embeddings`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.embeddings import (
    AsyncEmbeddingCache as AsyncEmbeddingCache,
)
from tempest_agents.genai.embeddings import (
    Embedder as Embedder,
)
from tempest_agents.genai.embeddings import (
    EmbeddingCache as EmbeddingCache,
)
from tempest_agents.genai.embeddings import (
    InMemoryEmbeddingCache as InMemoryEmbeddingCache,
)
from tempest_agents.genai.embeddings import (
    RedisEmbeddingCache as RedisEmbeddingCache,
)
from tempest_agents.genai.embeddings import (
    cosine_similarity as cosine_similarity,
)

__all__: list[str] = [
    "AsyncEmbeddingCache",
    "Embedder",
    "EmbeddingCache",
    "InMemoryEmbeddingCache",
    "RedisEmbeddingCache",
    "cosine_similarity",
]
