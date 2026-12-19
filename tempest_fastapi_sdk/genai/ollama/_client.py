"""HTTP-client lifecycle and option mapping shared by the Ollama classes.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama._client`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama._client import (
    _build_options as _build_options,
)
from tempest_agents.genai.ollama._client import (
    _OllamaClientMixin as _OllamaClientMixin,
)
from tempest_agents.genai.ollama._client import (
    _require_httpx as _require_httpx,
)
