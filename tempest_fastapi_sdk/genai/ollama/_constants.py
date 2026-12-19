"""Constants and type aliases shared by the Ollama backend modules.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama._constants`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama._constants import (
    _CONTEXT_EXCEEDED as _CONTEXT_EXCEEDED,
)
from tempest_agents.genai.ollama._constants import (
    _HF_TO_OLLAMA_OPTION as _HF_TO_OLLAMA_OPTION,
)
from tempest_agents.genai.ollama._constants import (
    _LOGGER as _LOGGER,
)
from tempest_agents.genai.ollama._constants import (
    _THINK_LEVELS as _THINK_LEVELS,
)
from tempest_agents.genai.ollama._constants import (
    _THINKING_UNSUPPORTED as _THINKING_UNSUPPORTED,
)
from tempest_agents.genai.ollama._constants import (
    _TRUNCATION_SLACK_TOKENS as _TRUNCATION_SLACK_TOKENS,
)
from tempest_agents.genai.ollama._constants import (
    DEFAULT_OLLAMA_URL as DEFAULT_OLLAMA_URL,
)
from tempest_agents.genai.ollama._constants import (
    ThinkLevel as ThinkLevel,
)
