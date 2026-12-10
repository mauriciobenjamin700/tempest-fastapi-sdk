"""Opt-in FastAPI router for the chat module.

:func:`make_chat_router` wires :class:`ChatService` onto the HTTP
endpoints a chat product needs — start a conversation, list yours, post
and page messages, and (when the service has an
:class:`~tempest_fastapi_sdk.sse.SSEBroker`) subscribe to live messages
over SSE. Same factory shape as
:func:`tempest_fastapi_sdk.webpush.make_web_push_router`: the caller supplies
how a request-scoped service and the current user are resolved; the
router owns only the HTTP surface and the participant guard.
"""

from __future__ import annotations

import inspect
import json
import time
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.api.dependencies._session import session_provider_for
from tempest_fastapi_sdk.api.route_docs import RouteDocs
from tempest_fastapi_sdk.chat.schemas import (
    MESSAGES_PAGE_SIZE_MAX,
    ConversationCreateSchema,
    ConversationResponseSchema,
    ConversationUpdateSchema,
    ForwardSchema,
    MarkReadSchema,
    MessageCreateSchema,
    MessageEditSchema,
    MessageResponseSchema,
    ParticipantPreferencesSchema,
    ParticipantResponseSchema,
    ReactionCreateSchema,
)
from tempest_fastapi_sdk.chat.service import PARTICIPANT_REMOVED_EVENT, ChatService
from tempest_fastapi_sdk.exceptions import ForbiddenException, NotFoundException
from tempest_fastapi_sdk.sse.event_stream import sse_response
from tempest_fastapi_sdk.utils.datetime import to_utc

if TYPE_CHECKING:
    pass

MEMBERSHIP_RECHECK_SECONDS: float = 30.0
"""Default interval between membership re-checks on an open stream.

The removal event closes a stream the moment the SDK's own ``leave`` or
``remove_participant`` runs; the re-check is what catches a membership
ended by any other path — a script, an admin panel, a direct ``UPDATE``.
"""


async def _aclose(iterator: object) -> None:
    """Close an async generator if it is one.

    ``session_factory`` and the stream body are typed as plain async
    iterators, which carry no ``aclose``; the ones that matter — every
    ``async def`` with ``yield`` — do, and closing them is what runs
    their ``finally`` now instead of whenever the garbage collector
    gets to it.

    Args:
        iterator (object): The iterator to close.
    """
    close = getattr(iterator, "aclose", None)
    if close is not None:
        await close()


def _removed_user_id(chunk: bytes) -> str | None:
    """Return the user a ``participant.removed`` frame names, if it is one.

    Args:
        chunk (bytes): One encoded SSE frame, as the broker's stream
            yields it.

    Returns:
        str | None: The removed user's id, or ``None`` for any other
        frame (messages, heartbeats, malformed payloads).
    """
    lines = chunk.decode("utf-8", errors="replace").splitlines()
    if f"event: {PARTICIPANT_REMOVED_EVENT}" not in lines:
        return None
    payload = "\n".join(
        line.removeprefix("data: ") for line in lines if line.startswith("data: ")
    )
    try:
        data: Any = json.loads(payload)
    except ValueError:
        return None
    user_id = data.get("user_id") if isinstance(data, dict) else None
    return str(user_id) if user_id is not None else None


_MESSAGE_EVENTS: frozenset[str] = frozenset(
    {"message", "message.edited", "message.revoked", "message.reaction"},
)
"""SSE events whose payload is a ``MessageResponseSchema``."""


def _parse_instant(value: Any) -> datetime | None:
    """Read an ISO-8601 instant from a frame payload, normalized to UTC.

    Args:
        value (Any): The JSON value, usually a string.

    Returns:
        datetime | None: The instant, or ``None`` when absent or not a
        valid timestamp.
    """
    if not isinstance(value, str):
        return None
    try:
        return to_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def _scope_frame(chunk: bytes, history_from: datetime) -> bytes | None:
    """Fit one broker frame to a subscriber's ``history_from``.

    The broker fans one payload to every subscriber, but a member added
    without the group's backlog must not receive it through the stream
    either. A message frame (new, edited, revoked or reacted) for a
    message older than ``history_from`` is dropped, and a reply whose
    quoted parent is older keeps its stub with an empty excerpt. Every
    other frame passes through unchanged.

    Args:
        chunk (bytes): One encoded SSE frame.
        history_from (datetime): The subscriber's earliest visible
            instant.

    Returns:
        bytes | None: The frame to send, or ``None`` to drop it.
    """
    lines = chunk.decode("utf-8", errors="replace").splitlines()
    events = [
        line.removeprefix("event: ") for line in lines if line.startswith("event: ")
    ]
    if not events or events[0] not in _MESSAGE_EVENTS:
        return chunk
    payload = "\n".join(
        line.removeprefix("data: ") for line in lines if line.startswith("data: ")
    )
    try:
        data: Any = json.loads(payload)
    except ValueError:
        return chunk
    if not isinstance(data, dict):
        return chunk
    start = to_utc(history_from)
    created_at = _parse_instant(data.get("created_at"))
    if created_at is not None and created_at < start:
        return None
    reply = data.get("reply_to")
    if not isinstance(reply, dict) or not reply.get("excerpt"):
        return chunk
    quoted_at = _parse_instant(reply.get("created_at"))
    if quoted_at is None or quoted_at >= start:
        return chunk
    data["reply_to"] = {**reply, "excerpt": ""}
    kept = [line for line in lines if line and not line.startswith("data: ")]
    frame = "\n".join([*kept, f"data: {json.dumps(data, default=str)}"])
    return f"{frame}\n\n".encode()


def make_chat_router(
    *,
    service_factory: Callable[[AsyncSession], ChatService],
    session_factory: Callable[..., AsyncIterator[AsyncSession]],
    current_user_id: Callable[..., Any],
    prefix: str = "/api/chat",
    tags: list[str] | None = None,
    max_page_size: int = MESSAGES_PAGE_SIZE_MAX,
    membership_recheck_seconds: float | None = MEMBERSHIP_RECHECK_SECONDS,
    stream_session_factory: Callable[[], AsyncIterator[AsyncSession]] | None = None,
    docs_locale: str | None = None,
) -> APIRouter:
    """Build the chat router.

    Endpoints (all require authentication via ``current_user_id``):

    * ``POST {prefix}/conversations`` -> start a conversation (creator is
      auto-added as a participant).
    * ``GET {prefix}/conversations`` -> list the caller's conversations,
      pinned first then newest.
    * ``GET {prefix}/conversations/{id}`` -> one conversation with its
      participants.
    * ``PATCH {prefix}/conversations/{id}`` -> edit a group's title or
      description.
    * ``PUT {prefix}/conversations/{id}/preferences`` -> pin, archive or
      mute for the caller only.
    * ``POST {prefix}/conversations/{id}/participants`` -> add members to
      a group.
    * ``DELETE {prefix}/conversations/{id}/participants/{participant_id}``
      -> remove a member from a group.
    * ``POST {prefix}/conversations/{id}/leave`` -> leave a conversation.
    * ``POST {prefix}/conversations/{id}/read`` -> move the caller's read
      watermark.
    * ``POST {prefix}/conversations/{id}/messages`` -> post a message
      (caller must be a participant).
    * ``GET {prefix}/conversations/{id}/messages`` -> page the history
      (participant only).
    * ``PATCH {prefix}/messages/{message_id}`` -> edit a message you sent.
    * ``DELETE {prefix}/messages/{message_id}`` -> delete a message for
      everyone, leaving a tombstone.
    * ``PUT {prefix}/messages/{message_id}/reaction`` -> react, replacing
      your previous reaction (needs a service built with ``reactions=``).
    * ``DELETE {prefix}/messages/{message_id}/reaction`` -> remove your
      reaction.
    * ``POST {prefix}/messages/{message_id}/forward`` -> forward a message
      into other conversations.
    * ``GET {prefix}/conversations/{id}/stream`` -> SSE stream of new
      messages (participant only; requires the service to carry an
      ``SSEBroker``).

    The stream does **not** hold a database session while it is open.
    The participant check takes its session as
    ``Depends(session_factory, scope="function")``, which FastAPI closes
    when the endpoint returns, before the first byte is streamed; a
    session with the default scope would stay open — connection checked
    out, transaction begun — for as long as the client stays connected,
    so a few hundred idle tabs would drain the pool. A dependency the
    caller wires into ``current_user_id`` that itself takes a session is
    outside this guarantee.

    The stream also ends when the membership does: a
    ``participant.removed`` event naming the subscriber is delivered and
    then the stream closes, and every ``membership_recheck_seconds`` —
    measured on the frames the stream yields, heartbeats included — the
    membership is read again on a short-lived session, which catches a
    removal made outside :class:`ChatService`. That re-check runs while
    the response is streaming, outside FastAPI's dependency resolution,
    so it opens its session by calling ``stream_session_factory()`` —
    which defaults to ``session_factory`` when that one takes no
    parameters.

    Args:
        service_factory (Callable[[AsyncSession], ChatService]): Builds a
            request-scoped :class:`ChatService` from the yielded session.
        session_factory (Callable[..., AsyncIterator[AsyncSession]]):
            FastAPI dependency yielding a request-scoped DB session — the
            project's ``get_session``, sub-dependencies included
            (``get_session(request: Request)``), or
            ``db.session_dependency``. An (async) generator function is
            registered as ``Depends(session_factory)`` itself, so
            ``app.dependency_overrides[session_factory]`` reaches these
            routes; any other zero-argument callable returning an async
            iterator is wrapped and iterated.
        current_user_id (Callable[..., Any]): FastAPI dependency resolving
            the authenticated user's :class:`~uuid.UUID`.
        prefix (str): URL prefix. Defaults to ``"/api/chat"``.
        tags (list[str] | None): OpenAPI tags. Defaults to ``["chat"]``.
        max_page_size (int): Largest ``page_size`` the history endpoint
            accepts; above it the request is a ``422``. Defaults to
            :data:`~tempest_fastapi_sdk.chat.MESSAGES_PAGE_SIZE_MAX`.
        membership_recheck_seconds (float | None): How often an open
            stream re-reads the subscriber's membership. ``None`` turns
            the re-check off, leaving only the removal event to close
            the stream. Defaults to :data:`MEMBERSHIP_RECHECK_SECONDS`.
        stream_session_factory (Callable[[], AsyncIterator[AsyncSession]] | None):
            Zero-argument factory the open stream calls for the
            short-lived session of each membership re-check (for example
            ``db.session_dependency``). ``None`` reuses
            ``session_factory``, which then must take no parameters.
        docs_locale (str | None): Language of the OpenAPI ``summary``
            and ``description`` text — ``"en-US"`` or ``"pt-BR"``.
            ``None`` (default) reads ``API_DOCS_LOCALE`` through
            :class:`~tempest_fastapi_sdk.settings.ServerSettings`,
            whose default is ``"en-US"``.

    Returns:
        APIRouter: Ready to mount with ``app.include_router``.

    Raises:
        ValueError: When ``membership_recheck_seconds`` is set,
            ``stream_session_factory`` is ``None`` and ``session_factory``
            takes parameters — only FastAPI can fill them, and the
            re-check runs after the endpoint returned.
    """
    recheck_sessions: Callable[[], AsyncIterator[AsyncSession]] | None = (
        stream_session_factory
    )
    if recheck_sessions is None and not inspect.signature(session_factory).parameters:
        recheck_sessions = session_factory
    if recheck_sessions is None and membership_recheck_seconds is not None:
        raise ValueError(
            "make_chat_router: session_factory takes parameters that only "
            "FastAPI can fill, and the stream's membership re-check runs "
            "after the endpoint returned. Pass stream_session_factory= (a "
            "zero-argument factory such as db.session_dependency), or "
            "membership_recheck_seconds=None.",
        )

    route_docs: RouteDocs = RouteDocs(docs_locale)
    router = APIRouter(prefix=prefix, tags=list(tags or ["chat"]))

    _session = session_provider_for(session_factory)

    def _service(session: AsyncSession = Depends(_session)) -> ChatService:
        return service_factory(session)

    def _stream_service(
        session: AsyncSession = Depends(_session, scope="function"),
    ) -> ChatService:
        """Build the stream's service on a session closed before streaming.

        Args:
            session (AsyncSession): The session FastAPI closes when the
                stream endpoint returns.

        Returns:
            ChatService: The service for the participant check.
        """
        return service_factory(session)

    async def _still_member(
        sessions_factory: Callable[[], AsyncIterator[AsyncSession]],
        conversation_id: UUID,
        user_id: UUID,
    ) -> bool:
        """Re-read membership on a session that is closed before returning.

        The factory is closed the way FastAPI closes a dependency: it is
        resumed after its ``yield`` until it stops, so its cleanup runs
        before this returns. Closing it with ``aclose()`` alone throws
        ``GeneratorExit`` at the ``yield``, which does not reach a
        generator the factory itself iterates — the common
        ``async for session in get_session(): yield session`` — and that
        inner session stayed open until the event loop's async-generator
        finaliser got to the orphaned generator: every frame the stream
        sent went out with it still open, on 3.11, 3.12 and 3.13 alike.
        ``aclose()`` still runs when the check raises, or when the
        factory yields a second time.

        Args:
            sessions_factory (Callable[[], AsyncIterator[AsyncSession]]):
                Opens the short-lived session.
            conversation_id (UUID): The subscribed conversation.
            user_id (UUID): The subscriber.

        Returns:
            bool: Whether the user is still an active participant.
        """
        allowed = False
        sessions = sessions_factory()
        try:
            session = await anext(sessions, None)
            if session is not None:
                service = service_factory(session)
                allowed = await service.is_participant(conversation_id, user_id)
                await anext(sessions, None)
        finally:
            await _aclose(sessions)
        return allowed

    async def _member_stream(
        chunks: AsyncIterator[bytes],
        conversation_id: UUID,
        user_id: UUID,
        history_from: datetime | None = None,
    ) -> AsyncIterator[bytes]:
        """Relay a broker stream until the subscriber stops being a member.

        The ``participant.removed`` frame that names the subscriber is
        delivered before the stream ends, so the client learns why the
        connection closed; the reconnect an ``EventSource`` then attempts
        is refused by the participant check.

        With a ``history_from``, each frame is fitted to it first (see
        :func:`_scope_frame`): edits, reactions and revocations of a
        message older than the subscriber's history are dropped, and a
        reply quoting one carries an empty excerpt.

        Args:
            chunks (AsyncIterator[bytes]): The broker stream's frames.
            conversation_id (UUID): The subscribed conversation.
            user_id (UUID): The subscriber.
            history_from (datetime | None): The subscriber's
                ``history_from``, or ``None`` when they see the backlog.

        Yields:
            bytes: Each frame, until the membership ends.
        """
        me = str(user_id)
        checked_at = time.monotonic()
        try:
            async for chunk in chunks:
                if _removed_user_id(chunk) == me:
                    yield chunk
                    return
                elapsed = time.monotonic() - checked_at
                if (
                    recheck_sessions is not None
                    and membership_recheck_seconds is not None
                    and elapsed >= membership_recheck_seconds
                ):
                    allowed = await _still_member(
                        recheck_sessions, conversation_id, user_id
                    )
                    checked_at = time.monotonic()
                    if not allowed:
                        return
                if history_from is not None:
                    scoped = _scope_frame(chunk, history_from)
                    if scoped is None:
                        continue
                    chunk = scoped
                yield chunk
        finally:
            await _aclose(chunks)

    async def _require_participant(
        service: ChatService,
        conversation_id: UUID,
        user_id: UUID,
    ) -> None:
        if not await service.is_participant(conversation_id, user_id):
            raise ForbiddenException(message="You are not in this conversation.")

    @router.post(
        "/conversations",
        response_model=ConversationResponseSchema,
        status_code=status.HTTP_201_CREATED,
        summary=route_docs.summary("chat.start_conversation"),
        description=route_docs.description("chat.start_conversation"),
    )
    async def start_conversation(
        body: ConversationCreateSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Start a conversation with the caller as a participant.

        Args:
            body (ConversationCreateSchema): Participants + optional title.
            user_id (UUID): The authenticated creator.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The created conversation.
        """
        return await service.start_conversation(
            user_id,
            body.participant_ids,
            kind=body.kind,
            title=body.title,
            description=body.description,
        )

    @router.get(
        "/conversations",
        response_model=list[ConversationResponseSchema],
        summary=route_docs.summary("chat.list_conversations"),
        description=route_docs.description("chat.list_conversations"),
    )
    async def list_conversations(
        include_archived: bool = False,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> list[ConversationResponseSchema]:
        """List the caller's conversations, pinned first then newest.

        Args:
            include_archived (bool): Include archived threads.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            list[ConversationResponseSchema]: The caller's conversations,
            each carrying their own ``unread_count``.
        """
        return await service.list_conversations(
            user_id,
            include_archived=include_archived,
        )

    @router.get(
        "/conversations/{conversation_id}",
        response_model=ConversationResponseSchema,
        summary=route_docs.summary("chat.get_conversation"),
        description=route_docs.description("chat.get_conversation"),
    )
    async def get_conversation(
        conversation_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Return one conversation with its participants.

        Args:
            conversation_id (UUID): The conversation to read.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The conversation.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        await _require_participant(service, conversation_id, user_id)
        return await service.get_conversation(conversation_id)

    @router.patch(
        "/conversations/{conversation_id}",
        response_model=ConversationResponseSchema,
        summary=route_docs.summary("chat.update_conversation"),
        description=route_docs.description("chat.update_conversation"),
    )
    async def update_conversation(
        conversation_id: UUID,
        body: ConversationUpdateSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Edit a group's title or description.

        Args:
            conversation_id (UUID): The group.
            body (ConversationUpdateSchema): The new values.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the caller is not an admin or owner.
        """
        return await service.update_conversation(
            conversation_id,
            user_id,
            title=body.title,
            description=body.description,
        )

    @router.put(
        "/conversations/{conversation_id}/preferences",
        response_model=ParticipantResponseSchema,
        summary=route_docs.summary("chat.set_preferences"),
        description=route_docs.description("chat.set_preferences"),
    )
    async def set_preferences(
        conversation_id: UUID,
        body: ParticipantPreferencesSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ParticipantResponseSchema:
        """Pin, archive or mute the conversation for the caller only.

        Args:
            conversation_id (UUID): The conversation.
            body (ParticipantPreferencesSchema): What to change.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ParticipantResponseSchema: The caller's updated membership.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        return await service.set_preferences(
            conversation_id,
            user_id,
            is_pinned=body.is_pinned,
            is_archived=body.is_archived,
            muted_until=body.muted_until,
        )

    @router.post(
        "/conversations/{conversation_id}/participants",
        response_model=ConversationResponseSchema,
        summary=route_docs.summary("chat.add_participants"),
        description=route_docs.description("chat.add_participants"),
    )
    async def add_participants(
        conversation_id: UUID,
        body: ConversationCreateSchema,
        share_history: bool = False,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Add members to a group.

        Args:
            conversation_id (UUID): The group.
            body (ConversationCreateSchema): Carries
                ``participant_ids``; the other fields are ignored here.
            share_history (bool): Hand the backlog to the newcomers.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the caller is not an admin or owner.
        """
        return await service.add_participants(
            conversation_id,
            user_id,
            body.participant_ids,
            share_history=share_history,
        )

    @router.delete(
        "/conversations/{conversation_id}/participants/{participant_id}",
        response_model=ConversationResponseSchema,
        summary=route_docs.summary("chat.remove_participant"),
        description=route_docs.description("chat.remove_participant"),
    )
    async def remove_participant(
        conversation_id: UUID,
        participant_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Remove a member from a group.

        Args:
            conversation_id (UUID): The group.
            participant_id (UUID): Who to remove.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the caller is not an admin or owner.
        """
        return await service.remove_participant(
            conversation_id,
            user_id,
            participant_id,
        )

    @router.post(
        "/conversations/{conversation_id}/leave",
        response_model=ConversationResponseSchema,
        summary=route_docs.summary("chat.leave_conversation"),
        description=route_docs.description("chat.leave_conversation"),
    )
    async def leave_conversation(
        conversation_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ConversationResponseSchema:
        """Leave a conversation.

        Args:
            conversation_id (UUID): The conversation to leave.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        return await service.leave(conversation_id, user_id)

    @router.post(
        "/conversations/{conversation_id}/read",
        response_model=ParticipantResponseSchema,
        summary=route_docs.summary("chat.mark_read"),
        description=route_docs.description("chat.mark_read"),
    )
    async def mark_read(
        conversation_id: UUID,
        body: MarkReadSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> ParticipantResponseSchema:
        """Move the caller's read watermark.

        Args:
            conversation_id (UUID): The conversation being read.
            body (MarkReadSchema): Up to which message.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            ParticipantResponseSchema: The caller's updated membership.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        return await service.mark_read(
            conversation_id,
            user_id,
            message_id=body.message_id,
        )

    @router.post(
        "/conversations/{conversation_id}/messages",
        response_model=MessageResponseSchema,
        status_code=status.HTTP_201_CREATED,
        summary=route_docs.summary("chat.post_message"),
        description=route_docs.description("chat.post_message"),
    )
    async def post_message(
        conversation_id: UUID,
        body: MessageCreateSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> MessageResponseSchema:
        """Post a message to a conversation.

        Args:
            conversation_id (UUID): The target conversation.
            body (MessageCreateSchema): The message text.
            user_id (UUID): The authenticated sender.
            service (ChatService): Request-scoped service.

        Returns:
            MessageResponseSchema: The persisted message.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        await _require_participant(service, conversation_id, user_id)
        return await service.post_message(conversation_id, user_id, body)

    @router.get(
        "/conversations/{conversation_id}/messages",
        summary=route_docs.summary("chat.list_messages"),
        description=route_docs.description("chat.list_messages"),
    )
    async def list_messages(
        conversation_id: UUID,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=20, ge=1, le=max_page_size),
        with_receipts: bool = False,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> dict[str, Any]:
        """Page a conversation's message history (oldest first).

        Args:
            conversation_id (UUID): The conversation to read.
            page (int): 1-indexed page number, at least ``1``.
            page_size (int): Messages per page, from ``1`` to
                ``max_page_size``.
            with_receipts (bool): Attach delivery/read counts.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            dict[str, Any]: The paginated message payload.

        Raises:
            ForbiddenException: When the caller is not a participant.
        """
        await _require_participant(service, conversation_id, user_id)
        result = await service.list_messages(
            conversation_id,
            user_id=user_id,
            page=page,
            page_size=page_size,
            with_receipts=with_receipts,
        )
        return {**result}

    @router.patch(
        "/messages/{message_id}",
        response_model=MessageResponseSchema,
        summary=route_docs.summary("chat.edit_message"),
        description=route_docs.description("chat.edit_message"),
    )
    async def edit_message(
        message_id: UUID,
        body: MessageEditSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> MessageResponseSchema:
        """Edit a message you sent.

        Args:
            message_id (UUID): The message to edit.
            body (MessageEditSchema): The new text.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            MessageResponseSchema: The edited message.

        Raises:
            ForbiddenException: When the caller is not the sender.
        """
        return await service.edit_message(message_id, user_id, body.body)

    @router.delete(
        "/messages/{message_id}",
        response_model=MessageResponseSchema,
        summary=route_docs.summary("chat.revoke_message"),
        description=route_docs.description("chat.revoke_message"),
    )
    async def revoke_message(
        message_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> MessageResponseSchema:
        """Delete a message for everyone, leaving a tombstone.

        The storage keys the revoke orphaned are returned by the service
        for the caller to delete from storage; this router drops them,
        because a router that deletes objects would need the bucket.

        Args:
            message_id (UUID): The message to revoke.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            MessageResponseSchema: The tombstone.

        Raises:
            ForbiddenException: When the caller is not the sender.
        """
        message, _orphaned_keys = await service.revoke_message(message_id, user_id)
        return message

    @router.put(
        "/messages/{message_id}/reaction",
        response_model=MessageResponseSchema,
        summary=route_docs.summary("chat.react"),
        description=route_docs.description("chat.react"),
    )
    async def react(
        message_id: UUID,
        body: ReactionCreateSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> MessageResponseSchema:
        """React to a message, replacing your previous reaction.

        Args:
            message_id (UUID): The message.
            body (ReactionCreateSchema): The emoji.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            MessageResponseSchema: The message with reactions rebuilt.
        """
        return await service.react(message_id, user_id, body.emoji)

    @router.delete(
        "/messages/{message_id}/reaction",
        response_model=MessageResponseSchema,
        summary=route_docs.summary("chat.unreact"),
        description=route_docs.description("chat.unreact"),
    )
    async def unreact(
        message_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> MessageResponseSchema:
        """Remove your reaction from a message.

        Args:
            message_id (UUID): The message.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            MessageResponseSchema: The message with reactions rebuilt.
        """
        return await service.unreact(message_id, user_id)

    @router.post(
        "/messages/{message_id}/forward",
        response_model=list[MessageResponseSchema],
        summary=route_docs.summary("chat.forward_message"),
        description=route_docs.description("chat.forward_message"),
    )
    async def forward_message(
        message_id: UUID,
        body: ForwardSchema,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_service),
    ) -> list[MessageResponseSchema]:
        """Forward a message into other conversations.

        Args:
            message_id (UUID): The message to forward.
            body (ForwardSchema): Where to forward it.
            user_id (UUID): The authenticated user.
            service (ChatService): Request-scoped service.

        Returns:
            list[MessageResponseSchema]: One message per target.

        Raises:
            ForbiddenException: When the caller is not a participant of
                a target conversation.
        """
        return await service.forward(message_id, user_id, body.conversation_ids)

    @router.get(
        "/conversations/{conversation_id}/stream",
        summary=route_docs.summary("chat.stream_messages"),
        description=route_docs.description("chat.stream_messages"),
    )
    async def stream_messages(
        conversation_id: UUID,
        user_id: UUID = Depends(current_user_id),
        service: ChatService = Depends(_stream_service),
    ) -> StreamingResponse:
        """Subscribe to live messages for a conversation over SSE.

        The service's session is function-scoped on purpose: see
        :func:`make_chat_router` for why the stream must not hold one.

        Args:
            conversation_id (UUID): The conversation to subscribe to.
            user_id (UUID): The authenticated user.
            service (ChatService): Built on a session closed before the
                first byte is streamed.

        Returns:
            StreamingResponse: A ``text/event-stream`` response fanned by
            the broker, which ends when the caller's membership does.

        Raises:
            ForbiddenException: When the caller is not a participant.
            NotFoundException: When the service has no SSE broker.
        """
        allowed = await service.is_participant(conversation_id, user_id)
        broker = service.broker
        if not allowed:
            raise ForbiddenException(message="You are not in this conversation.")
        if broker is None:
            raise NotFoundException(message="Real-time streaming is not enabled.")
        membership = await service._membership(conversation_id, user_id)
        history_from = None if membership is None else membership.history_from
        channel = str(conversation_id)
        stream = broker.register(channel)
        return sse_response(
            _member_stream(stream.stream(), conversation_id, user_id, history_from),
            on_disconnect=lambda: broker.unregister(channel, stream),
        )

    return router


__all__: list[str] = [
    "MEMBERSHIP_RECHECK_SECONDS",
    "make_chat_router",
]
