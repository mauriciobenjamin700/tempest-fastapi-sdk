"""HTTP surface of :class:`AIChatPipeline`: request schemas and the router.

Split out of :mod:`tempest_fastapi_sdk.genai.pipeline`, which re-exports
:func:`make_ai_chat_router` and the request schemas; import them from there.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import Field
from starlette.responses import StreamingResponse

from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.genai._pipeline_types import (
    AIChatResult,
    HistoryRole,
)
from tempest_fastapi_sdk.schemas.base import BaseSchema
from tempest_fastapi_sdk.sse import ServerSentEvent, sse_response

if TYPE_CHECKING:
    from tempest_fastapi_sdk.genai.pipeline import AIChatPipeline


class AIChatTurnSchema(BaseSchema):
    """One prior chat turn in an :class:`AIChatRequestSchema`.

    Attributes:
        role (HistoryRole): The speaker role — ``"user"`` or
            ``"assistant"`` only. A client-supplied ``"system"`` (or
            ``"tool"``) turn would sit in the prompt with the authority of
            the server's own system prompt, so the body is refused with
            ``422`` instead.
        content (str): The message text.
    """

    role: HistoryRole
    content: str


class AIChatRequestSchema(BaseSchema):
    """Request body for the AI-chat router endpoints.

    There is no ``user_id`` field: the owner of the conversation comes from
    the router's ``current_user_id`` dependency, never from the body (a
    ``user_id`` sent by an older client is ignored).

    Attributes:
        chat_id (str): The active chat.
        content (str): The user's message.
        history (list[AIChatTurnSchema]): Prior turns (caller-supplied;
            the pipeline is stateless). Screened by the pipeline's
            moderator like ``content``.
        images (list[str]): Base64 images for a multimodal model.
        use_web_search (bool): Augment the prompt with web context.
        speak (bool): Synthesize the reply to audio (``/chat`` only).
    """

    chat_id: str
    content: str
    history: list[AIChatTurnSchema] = Field(default_factory=list)
    images: list[str] = Field(default_factory=list)
    use_web_search: bool = False
    speak: bool = False


async def _anonymous_caller() -> None:
    """Resolve the caller when the router has no ``current_user_id``.

    Returns:
        None: Always — the pipeline then skips memory for the turn.
    """
    return None


def _as_owner(value: object) -> str | UUID | None:
    """Coerce what a ``current_user_id`` dependency returned to an owner key.

    Args:
        value (object): The dependency's return value (a ``UUID``, a string,
            an integer id, or ``None`` for an anonymous caller).

    Returns:
        str | UUID | None: ``None`` and ``UUID`` unchanged, anything else as
        its string form.
    """
    if value is None or isinstance(value, UUID):
        return value
    return str(value)


def make_ai_chat_router(
    pipeline: AIChatPipeline,
    *,
    prefix: str = "/api/ai-chat",
    tags: list[str] | None = None,
    current_user_id: Callable[..., Any] | None = None,
    dependencies: Sequence[Any] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Mount an :class:`AIChatPipeline` on HTTP endpoints.

    Registers two endpoints:

    * ``POST {prefix}/chat`` — a full turn returning an
      :class:`AIChatResult` (reply, sources, memory hits, tool names,
      optional audio).
    * ``POST {prefix}/chat/stream`` — the reply streamed token-by-token
      over SSE, ending with a ``done`` event.

    The router is stateless: ``history`` rides in on each request body and
    the caller persists it however they like (see the module docstring on
    why the ``chat/`` domain is intentionally not wired). The body is
    untrusted: history roles are limited to ``user``/``assistant``, and the
    conversation owner — the key memory is recalled and indexed under —
    comes from ``current_user_id``, never from the body.

    Args:
        pipeline (AIChatPipeline): The configured pipeline to expose.
        prefix (str): URL prefix. Defaults to ``"/api/ai-chat"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["ai-chat"]``.
        current_user_id (Callable[..., Any] | None): FastAPI dependency
            resolving the authenticated caller's user id. **Required** when
            the pipeline has a ``memory``: recalling under an id taken from
            the request would hand one user's past messages to anyone who
            names them. Without it, turns run with no memory owner.
        dependencies (Sequence[Any] | None): Applied to every route —
            where authentication and rate limiting go.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When the pipeline has a ``memory`` and no
            ``current_user_id`` was given.
    """
    if pipeline.memory is not None and current_user_id is None:
        raise ValueError(
            "make_ai_chat_router: a pipeline with memory= needs "
            "current_user_id=: taking the user id from the request would let "
            "a caller recall somebody else's memory",
        )

    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(
        prefix=prefix,
        tags=list(tags or ["ai-chat"]),
        dependencies=list(dependencies or []),
    )
    user_dep: Any = Depends(current_user_id or _anonymous_caller)

    @router.post(
        "/chat",
        response_model=AIChatResult,
        summary=route_docs.summary("ai_chat.chat"),
        description=route_docs.description("ai_chat.chat"),
    )
    async def chat(
        body: AIChatRequestSchema,
        user_id: object = user_dep,
    ) -> AIChatResult:
        """Produce a full grounded reply for one chat turn.

        Args:
            body (AIChatRequestSchema): The turn request.
            user_id (object): The caller, resolved by ``current_user_id``.

        Returns:
            AIChatResult: The reply and everything produced with it.
        """
        return await pipeline.respond(
            user_id=_as_owner(user_id),
            chat_id=body.chat_id,
            content=body.content,
            history=[turn.model_dump() for turn in body.history],
            images=body.images or None,
            use_web_search=body.use_web_search,
            speak=body.speak,
        )

    @router.post(
        "/chat/stream",
        summary=route_docs.summary("ai_chat.chat_stream"),
        description=route_docs.description("ai_chat.chat_stream"),
    )
    async def chat_stream(
        body: AIChatRequestSchema,
        user_id: object = user_dep,
    ) -> StreamingResponse:
        """Stream the reply token-by-token over SSE.

        Args:
            body (AIChatRequestSchema): The turn request.
            user_id (object): The caller, resolved by ``current_user_id``.

        Returns:
            StreamingResponse: A ``text/event-stream`` of token events,
            ending with a ``done`` event.
        """
        owner = _as_owner(user_id)

        async def _events() -> AsyncIterator[bytes]:
            async for piece in pipeline.stream(
                user_id=owner,
                chat_id=body.chat_id,
                content=body.content,
                history=[turn.model_dump() for turn in body.history],
                images=body.images or None,
                use_web_search=body.use_web_search,
            ):
                yield ServerSentEvent(data=piece).encode().encode("utf-8")
            yield ServerSentEvent(data="", event="done").encode().encode("utf-8")

        return sse_response(_events())

    return router
