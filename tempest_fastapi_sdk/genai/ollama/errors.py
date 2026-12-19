"""Errors the Ollama backend raises and the helpers that raise them.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama.errors`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama.errors import (
    OllamaContextExceededError as OllamaContextExceededError,
)
from tempest_agents.genai.ollama.errors import (
    OllamaError as OllamaError,
)
from tempest_agents.genai.ollama.errors import (
    OllamaFormatIgnoredError as OllamaFormatIgnoredError,
)
from tempest_agents.genai.ollama.errors import (
    OllamaThinkingUnsupportedError as OllamaThinkingUnsupportedError,
)
from tempest_agents.genai.ollama.errors import (
    _context_exceeded as _context_exceeded,
)
from tempest_agents.genai.ollama.errors import (
    _int_or_none as _int_or_none,
)
from tempest_agents.genai.ollama.errors import (
    _raise_for_refusal as _raise_for_refusal,
)
from tempest_agents.genai.ollama.errors import (
    _raise_for_status as _raise_for_status,
)
from tempest_agents.genai.ollama.errors import (
    _raise_on_error as _raise_on_error,
)
