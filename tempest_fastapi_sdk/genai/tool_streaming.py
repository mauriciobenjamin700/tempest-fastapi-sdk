"""Streaming a reply that may call tools, in a single generation.

:meth:`~tempest_fastapi_sdk.genai.AIChatPipeline.stream` used to resolve
tools with a non-streamed ``chat_with_tools`` loop and then generate the
answer **again** with ``stream_chat``: two generations per turn, and the
second one went out without the tool specs, so a model that still wanted a
tool wrote a call nobody parsed (Ollama failed it with ``error parsing tool
call`` and the stream died empty). A :class:`ToolStreamingBackend` streams
the one generation with the tools attached: text arrives as
:class:`StreamTextDelta`, and a request for tools arrives as one
:class:`StreamToolCalls` at the end of that generation.

Since 1.3.1 (#1099) the implementation lives in
:mod:`tempest_agents.genai.tool_streaming`, part of the framework-free AI core of
``tempest-agents``; this module keeps the historical import path and
serves the very same objects.
"""

from tempest_agents.genai.tool_streaming import (
    ChatStreamEvent as ChatStreamEvent,
)
from tempest_agents.genai.tool_streaming import (
    StreamTextDelta as StreamTextDelta,
)
from tempest_agents.genai.tool_streaming import (
    StreamToolCalls as StreamToolCalls,
)
from tempest_agents.genai.tool_streaming import (
    ToolStreamingBackend as ToolStreamingBackend,
)

__all__: list[str] = [
    "ChatStreamEvent",
    "StreamTextDelta",
    "StreamToolCalls",
    "ToolStreamingBackend",
]
