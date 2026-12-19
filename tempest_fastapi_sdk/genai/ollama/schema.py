"""Strict JSON schema for the Ollama ``format`` constraint.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.ollama.schema`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.ollama.schema import (
    _require_every_property as _require_every_property,
)
from tempest_agents.genai.ollama.schema import (
    _require_node_properties as _require_node_properties,
)
