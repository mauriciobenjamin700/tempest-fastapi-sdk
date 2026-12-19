"""Slice text into overlapping chunks sized for prompts or embeddings.

Generic and dependency-free: works on any string (a scraped web page, a
PDF page, a database field), not just PDFs. Overlap keeps a fact that
straddles a boundary whole in at least one chunk.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.chunking`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.chunking import (
    chunk_text as chunk_text,
)

__all__: list[str] = [
    "chunk_text",
]
