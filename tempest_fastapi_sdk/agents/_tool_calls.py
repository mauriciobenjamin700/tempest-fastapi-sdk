"""Normalize what a model hands back as a tool call.

Two shapes reach the tool loops of :class:`~tempest_fastapi_sdk.agents.Agent`
and :class:`~tempest_fastapi_sdk.genai.AIChatPipeline`: the backend's native
``tool_calls`` list, and — from models that pick the right tool and the right
arguments but never use the native channel — the same call written as JSON in
the reply's ``content``. :func:`parse_text_tool_calls` turns the second shape
into the first, so both loops dispatch it the same way.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.agents._tool_calls`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.agents._tool_calls import (
    _FENCE as _FENCE,
)
from tempest_agents.agents._tool_calls import (
    _decode_values as _decode_values,
)
from tempest_agents.agents._tool_calls import (
    parse_arguments as parse_arguments,
)
from tempest_agents.agents._tool_calls import (
    parse_text_tool_calls as parse_text_tool_calls,
)
