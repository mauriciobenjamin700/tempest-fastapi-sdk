"""Detection of a prompt the Ollama daemon truncated without an error.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama._truncation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama._truncation import (
    _OllamaTruncationMixin as _OllamaTruncationMixin,
)
