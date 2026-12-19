"""Request bodies, cache keys and single calls of the Ollama generator.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama._requests`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama._requests import (
    _OllamaRequestMixin as _OllamaRequestMixin,
)
