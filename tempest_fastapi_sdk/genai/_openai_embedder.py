"""Embeddings over an OpenAI-compatible ``/embeddings`` endpoint.

Split out of :mod:`tempest_fastapi_sdk.genai.openai_compat`, which re-exports
:class:`OpenAICompatEmbedder`; import it from there.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._openai_embedder`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._openai_embedder import (
    OpenAICompatEmbedder as OpenAICompatEmbedder,
)
