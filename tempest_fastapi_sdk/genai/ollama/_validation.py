"""Validation of the ``think`` and ``truncate`` request fields.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama._validation`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama._validation import (
    _check_think as _check_think,
)
from tempest_agents.genai.ollama._validation import (
    _check_truncate as _check_truncate,
)
