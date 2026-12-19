"""The recall algorithm every chat-memory backend shares.

:class:`~tempest_fastapi_sdk.genai.rag.ChatMemory` (ChromaDB) and
:class:`~tempest_fastapi_sdk.genai.rag.PgChatMemory` (pgvector) store
messages differently but rank them the same way: a similarity floor on the
raw cosine similarity, then a blend with an exponential recency decay. That
ranking lives here, once, so the two backends cannot drift apart. Nothing in
this module imports a database driver.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.memory`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.memory import (
    ChatMemoryStore as ChatMemoryStore,
)
from tempest_agents.genai.rag.memory import (
    MemoryHit as MemoryHit,
)
from tempest_agents.genai.rag.memory import (
    _check_candidate_multiplier as _check_candidate_multiplier,
)
from tempest_agents.genai.rag.memory import (
    _MemoryCandidate as _MemoryCandidate,
)
from tempest_agents.genai.rag.memory import (
    _rank_hits as _rank_hits,
)

__all__: list[str] = [
    "ChatMemoryStore",
    "MemoryHit",
]
