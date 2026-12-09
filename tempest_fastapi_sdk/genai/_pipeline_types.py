"""Value types shared by :class:`AIChatPipeline` and its HTTP router.

Split out of :mod:`tempest_fastapi_sdk.genai.pipeline`, which re-exports
every name here; import them from there. They live apart so the router
module can use them without importing the pipeline itself.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field

from tempest_fastapi_sdk.genai.rag.memory import MemoryHit
from tempest_fastapi_sdk.genai.rag.schemas import SearchResult
from tempest_fastapi_sdk.schemas.base import BaseSchema

StreamModeration = Literal["incremental", "buffered"]
"""How :meth:`AIChatPipeline.stream` screens the reply when a moderator is set.

* ``"incremental"`` — every piece is checked (together with everything
  generated before it) **before** it is sent; the first flagged check stops
  the stream and sends ``blocked_message``. Pieces already sent stay sent.
* ``"buffered"`` — the whole reply is generated and checked first, then
  sent as a single piece; nothing reaches the client before the verdict.
"""

HistoryRole = Literal["user", "assistant"]
"""Roles a request body may use for a prior turn in the AI-chat router."""


@dataclass
class Tool:
    """A callable the LLM can invoke by name during a chat turn.

    Attributes:
        name (str): The function name the model calls.
        description (str): What the tool does (shown to the model).
        parameters (dict[str, Any]): JSON-schema of the tool's arguments.
        handler (Callable[[dict[str, Any]], Awaitable[str]]): Async
            function invoked with the parsed arguments; returns the tool
            result as a string fed back to the model.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], Awaitable[str]]

    def to_spec(self) -> dict[str, Any]:
        """Render the tool as an OpenAI / Ollama function specification.

        Returns:
            dict[str, Any]: The ``{"type": "function", "function": {...}}``
            spec passed to the backend's ``chat_with_tools``.
        """
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class AIChatResult(BaseSchema):
    """The outcome of one :meth:`AIChatPipeline.respond` turn.

    Attributes:
        reply (str): The assistant's final text reply.
        sources (list[SearchResult]): Web sources used to augment the
            prompt (empty unless web search ran).
        memory_hits (list[MemoryHit]): Past messages recalled from memory
            and injected into the system prompt (empty when no memory).
        tool_calls_made (list[str]): Names of the tools invoked, in order
            (empty when no tool loop ran).
        audio_base64 (str | None): Base64-encoded WAV of the reply when
            ``speak=True`` and a TTS backend is configured, else ``None``.
    """

    reply: str
    sources: list[SearchResult] = Field(default_factory=list)
    memory_hits: list[MemoryHit] = Field(default_factory=list)
    tool_calls_made: list[str] = Field(default_factory=list)
    audio_base64: str | None = None
