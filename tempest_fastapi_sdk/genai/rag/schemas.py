"""Schemas for the RAG context layer (web search + PDF).

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.schemas`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.schemas import (
    Chunk as Chunk,
)
from tempest_agents.genai.rag.schemas import (
    Document as Document,
)
from tempest_agents.genai.rag.schemas import (
    PdfPage as PdfPage,
)
from tempest_agents.genai.rag.schemas import (
    SearchResult as SearchResult,
)

__all__: list[str] = [
    "Chunk",
    "Document",
    "PdfPage",
    "SearchResult",
]
