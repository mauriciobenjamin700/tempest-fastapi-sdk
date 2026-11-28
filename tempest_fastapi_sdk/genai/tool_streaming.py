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
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai.schemas import GenerationConfig


@dataclass(frozen=True)
class StreamTextDelta:
    """A piece of the reply text, as the model produced it.

    Attributes:
        text (str): The piece; never empty.
    """

    text: str


@dataclass(frozen=True)
class StreamToolCalls:
    """The tools the model asked for, closing one generation.

    Attributes:
        calls (list[dict[str, Any]]): The calls in the shape the same
            backend's ``chat_with_tools`` returns in ``tool_calls``:
            ``{"function": {"name": str, "arguments": ...}}``, plus ``id``
            and ``type`` when the provider sends them. ``arguments`` is a
            dict on Ollama and a JSON **string** on the OpenAI wire; the
            pipeline accepts both.
    """

    calls: list[dict[str, Any]] = field(default_factory=list)


ChatStreamEvent = StreamTextDelta | StreamToolCalls
"""One event of :meth:`ToolStreamingBackend.stream_chat_with_tools`."""


@runtime_checkable
class ToolStreamingBackend(Protocol):
    """A backend that streams a reply with tools attached, in one pass.

    Implemented by :class:`~tempest_fastapi_sdk.genai.ollama.OllamaGenerator`
    (``/api/chat`` with ``stream`` and ``tools``),
    :class:`~tempest_fastapi_sdk.genai.OpenAICompatGenerator`
    (``chat/completions`` with ``stream`` and ``tools``) and the testing
    ``FakeToolStreamingBackend``. :class:`~tempest_fastapi_sdk.genai.AIChatPipeline`
    uses it whenever it has tools; without it, the pipeline keeps the
    resolve-then-stream path.
    """

    def stream_chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[Any],
        *,
        config: GenerationConfig | None = ...,
        **kwargs: Any,
    ) -> AsyncIterator[ChatStreamEvent]:
        """Stream one generation for ``messages`` with ``tools`` available.

        Args:
            messages (list[dict[str, Any]]): The conversation, oldest first,
                in the shape ``chat_with_tools`` accepts (assistant turns
                with ``tool_calls`` and ``role: tool`` results included).
            tools (list[Any]): The tool specs, the same list
                ``chat_with_tools`` takes (``{"type": "function",
                "function": {...}}``).
            config (GenerationConfig | None): Generation parameters; ``None``
                uses the defaults.
            **kwargs (Any): Extra generation parameters, overriding ``config``.

        Returns:
            AsyncIterator[ChatStreamEvent]: :class:`StreamTextDelta` pieces
            as they arrive and, when the model asked for tools, one
            :class:`StreamToolCalls` last.
        """
        ...


__all__: list[str] = [
    "ChatStreamEvent",
    "StreamTextDelta",
    "StreamToolCalls",
    "ToolStreamingBackend",
]
