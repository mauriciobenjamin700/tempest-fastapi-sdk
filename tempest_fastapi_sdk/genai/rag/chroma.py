"""ChromaDB-backed vector storage — a swappable store plus chat memory.

Two independent building blocks live here, both persisted by ChromaDB and
both keeping the ``chromadb`` import lazy so this module (and the whole
``rag`` package) imports without the ``[genai-chroma]`` extra installed:

- :class:`ChromaVectorStore` implements the :class:`VectorStore` protocol
  (``add`` / ``search``) so it drops into :class:`Retriever` in place of
  the in-memory or pgvector stores.
- :class:`ChatMemory` is a purpose-built, recency-aware memory for chat
  messages: per-message embedding + upsert with metadata, recall scoped
  to a single user (optionally excluding the current chat), a similarity
  floor, a recency-decay re-rank, and a soft per-user quota. It is *not* a
  ``VectorStore`` — it needs metadata-filtered queries the protocol does
  not express.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.chroma`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.chroma import (
    DEFAULT_REEMBED_BATCH as DEFAULT_REEMBED_BATCH,
)
from tempest_agents.genai.rag.chroma import (
    ChatMemory as ChatMemory,
)
from tempest_agents.genai.rag.chroma import (
    ChromaVectorStore as ChromaVectorStore,
)
from tempest_agents.genai.rag.chroma import (
    MemoryHit as MemoryHit,
)

__all__: list[str] = [
    "DEFAULT_REEMBED_BATCH",
    "ChatMemory",
    "ChromaVectorStore",
    "MemoryHit",
]
