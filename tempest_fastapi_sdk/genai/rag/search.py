"""Web search backends — pluggable, defaulting to SearXNG.

Mirrors the leviathan pattern: a thin async client over SearXNG's JSON
API (``GET /search?format=json``), returning :class:`SearchResult`s that
downstream code extracts and feeds to an LLM. The backend is a Protocol,
so a project can swap SearXNG for another provider without touching call
sites. The :class:`~tempest_fastapi_sdk.utils.http_client.HTTPClient` is
injected so its connection pool is reused (typically from the FastAPI
lifespan) and every query gets retry/backoff + a circuit-breaker for free.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.rag.search`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.rag.search import (
    SearxngBackend as SearxngBackend,
)
from tempest_agents.genai.rag.search import (
    WebSearch as WebSearch,
)
from tempest_agents.genai.rag.search import (
    WebSearchBackend as WebSearchBackend,
)

__all__: list[str] = [
    "SearxngBackend",
    "WebSearch",
    "WebSearchBackend",
]
