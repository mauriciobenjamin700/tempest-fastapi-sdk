"""Read PDFs into LLM-ready text and chunks, using PyMuPDF.

Point an LLM at a knowledge base of PDFs: :class:`PdfReader` extracts
clean, reading-order text per page (PyMuPDF / ``pymupdf`` — richer and
more accurate than ``pypdf``), exposes document metadata, and slices the
text into overlapping :class:`Chunk`s sized to drop into a prompt or an
embedding index.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.pdf`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.pdf import (
    PdfReader as PdfReader,
)

__all__: list[str] = [
    "PdfReader",
]
