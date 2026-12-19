"""Assemble retrieved sources into a single prompt-ready context block.

Turns web :class:`SearchResult`s and PDF :class:`Chunk`s into one plain-text
block you drop straight into a system/user prompt. Each source is
delimited and labeled with its origin so the model can cite it. Mirrors
the leviathan ContextBuilder: plain text, clear structure, optional
truncation per source.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.context`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.context import (
    build_context as build_context,
)

__all__: list[str] = [
    "build_context",
]
