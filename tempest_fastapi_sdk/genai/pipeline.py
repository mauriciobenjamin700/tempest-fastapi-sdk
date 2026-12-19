"""Composable AI chat orchestrator tying the GenAI pieces together.

:class:`AIChatPipeline` is the opinionated-but-composable glue that turns
the individual GenAI building blocks into a single "send a message, get a
grounded reply" call — so a monolith no longer needs a separate
``llm-api`` service. You hand it a text backend and, optionally, the
extras you want wired in; it composes them per turn:

* a :class:`~tempest_fastapi_sdk.genai.text.TextBackend` (required) — the
  LLM that actually generates the reply;
* a :class:`~tempest_fastapi_sdk.genai.rag.ChatMemory` or
  :class:`~tempest_fastapi_sdk.genai.rag.PgChatMemory` (optional) — auto
  recall of relevant past messages before the turn + auto indexing of
  both sides of the turn after it;
* a :class:`~tempest_fastapi_sdk.genai.rag.WebSearch` (optional) — augment
  the prompt with fresh web context when ``use_web_search=True``;
* a :class:`~tempest_fastapi_sdk.genai.audio.TextToSpeech` (optional) —
  synthesize the reply to audio when ``speak=True``;
* a list of :class:`Tool` (optional) — function-calling; when the backend
  exposes ``chat_with_tools`` the pipeline runs a bounded tool loop.

The companion :func:`make_ai_chat_router` mounts the pipeline on HTTP with
the same "hand it the pieces, get a working router" shape as
:func:`~tempest_fastapi_sdk.genai.make_genai_router`. It and the request
schemas load on first access, so this module imports without FastAPI.

Why not wire the SDK's ``chat/`` domain? That domain models a
human, multi-participant chat (many users in one room); an AI turn is a
single-user request/response with server-owned history. They are a poor
fit, so this pipeline is deliberately **stateless** — ``history`` comes in
on each request and callers persist it however they like (their own
tables, the ``chat/`` domain, nothing at all).

Since 1.3.1 (#1099) :class:`AIChatPipeline` and its types live in
:mod:`tempest_agents.genai.pipeline`, the framework-free AI core of
``tempest-agents``; this module serves the very same objects and keeps the
HTTP names, which stay in the SDK.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_agents.genai.pipeline import AIChatPipeline as AIChatPipeline
from tempest_agents.genai.pipeline import AIChatResult as AIChatResult
from tempest_agents.genai.pipeline import HistoryRole as HistoryRole
from tempest_agents.genai.pipeline import StreamModeration as StreamModeration
from tempest_agents.genai.pipeline import Tool as Tool

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai._pipeline_router import (
        AIChatRequestSchema as AIChatRequestSchema,
    )
    from tempest_fastapi_sdk.genai._pipeline_router import (
        AIChatTurnSchema as AIChatTurnSchema,
    )
    from tempest_fastapi_sdk.genai._pipeline_router import (
        make_ai_chat_router as make_ai_chat_router,
    )

_LAZY_ATTRIBUTES: dict[str, str] = {
    "AIChatRequestSchema": "tempest_fastapi_sdk.genai._pipeline_router",
    "AIChatTurnSchema": "tempest_fastapi_sdk.genai._pipeline_router",
    "make_ai_chat_router": "tempest_fastapi_sdk.genai._pipeline_router",
}
"""HTTP names re-exported from :mod:`._pipeline_router`, loaded on first access.

The router module imports FastAPI; loading it lazily keeps
:class:`AIChatPipeline` importable without the framework.
"""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import a re-exported HTTP name on first access and cache it.

        Defined only when not type checking, so a checker keeps reading the
        names from the ``TYPE_CHECKING`` block and still reports a typo.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object :mod:`._pipeline_router` exports under ``name``.

        Raises:
            AttributeError: When ``name`` is not one of the re-exports.
        """
        if name not in _LAZY_ATTRIBUTES:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


__all__: list[str] = [
    "AIChatPipeline",
    "AIChatRequestSchema",
    "AIChatResult",
    "AIChatTurnSchema",
    "HistoryRole",
    "StreamModeration",
    "Tool",
    "make_ai_chat_router",
]
