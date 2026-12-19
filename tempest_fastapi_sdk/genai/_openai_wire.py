"""OpenAI wire-format helpers shared by the chat generator and the embedder.

Split out of :mod:`tempest_fastapi_sdk.genai.openai_compat`, which re-exports
every name here; import them from there. Pure functions over the wire
payloads, plus the default API root both classes point at.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai._openai_wire`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai._openai_wire import (
    DEFAULT_OPENAI_URL as DEFAULT_OPENAI_URL,
)
from tempest_agents.genai._openai_wire import (
    _carries_document as _carries_document,
)
from tempest_agents.genai._openai_wire import (
    _merge_tool_call_fragment as _merge_tool_call_fragment,
)
from tempest_agents.genai._openai_wire import (
    _sse_delta as _sse_delta,
)
from tempest_agents.genai._openai_wire import (
    _wire_messages as _wire_messages,
)
