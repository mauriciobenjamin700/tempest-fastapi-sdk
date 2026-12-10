"""Business logic for a threaded messenger.

:class:`ChatService` ties the chat repositories into the operations a
messenger needs: start (or re-find) a conversation, post a message
idempotently, quote a reply, attach files, react, edit, revoke, forward,
and move the read watermarks. When an
:class:`~tempest_fastapi_sdk.sse.SSEBroker` is injected, every change is
also published to the conversation's channel, reusing the SDK's existing
SSE fan-out rather than adding a transport.

The service owns the decisions that are wrong the same way in every
service that takes them alone — watermarks instead of a receipt row per
reader, one reaction per person, a revoke that actually clears the body,
a direct conversation that cannot be created twice for the same pair.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

from tempest_fastapi_sdk.chat._service_core import (
    ChatMessageLike as ChatMessageLike,
)
from tempest_fastapi_sdk.chat._service_members import (
    PARTICIPANT_REMOVED_EVENT as PARTICIPANT_REMOVED_EVENT,
)
from tempest_fastapi_sdk.chat._service_members import _ChatMembersMixin
from tempest_fastapi_sdk.chat._service_messages import _ChatMessageOpsMixin
from tempest_fastapi_sdk.chat.constants import (
    ConversationKindEnum,
    MessageKindEnum,
    ParticipantRoleEnum,
    SystemEventEnum,
)
from tempest_fastapi_sdk.chat.schemas import (
    AttachmentResponseSchema,
    ConversationResponseSchema,
    MessageCreateSchema,
    MessageResponseSchema,
)
from tempest_fastapi_sdk.db.pages import OffsetPageDict
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.validation import ValidationException
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.repository import BaseRepository
    from tempest_fastapi_sdk.sse import SSEBroker


class ChatService(_ChatMessageOpsMixin, _ChatMembersMixin):
    """Create conversations, post messages, and keep read state.

    Attributes:
        conversations (BaseRepository[Any]): Conversation table.
        participants (BaseRepository[Any]): Participant join table.
        messages (BaseRepository[Any]): Message table.
        attachments (BaseRepository[Any] | None): Attachment table.
            ``None`` disables the media path — posting with
            ``attachment_ids`` then raises rather than silently dropping
            the files.
        reactions (BaseRepository[Any] | None): Reaction table. ``None``
            disables reacting the same way.
        broker (SSEBroker | None): Optional SSE fan-out; when set, every
            change is published to channel ``str(conversation_id)``.
    """

    def __init__(
        self,
        *,
        conversations: BaseRepository[Any],
        participants: BaseRepository[Any],
        messages: BaseRepository[Any],
        attachments: BaseRepository[Any] | None = None,
        reactions: BaseRepository[Any] | None = None,
        broker: SSEBroker | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            conversations (BaseRepository[Any]): Conversation repository.
            participants (BaseRepository[Any]): Participant repository.
            messages (BaseRepository[Any]): Message repository.
            attachments (BaseRepository[Any] | None): Attachment
                repository, when the product carries media.
            reactions (BaseRepository[Any] | None): Reaction repository,
                when the product has reactions.
            broker (SSEBroker | None): Optional real-time fan-out broker.
        """
        self.conversations: BaseRepository[Any] = conversations
        self.participants: BaseRepository[Any] = participants
        self.messages: BaseRepository[Any] = messages
        self.attachments: BaseRepository[Any] | None = attachments
        self.reactions: BaseRepository[Any] | None = reactions
        self.broker: SSEBroker | None = broker

    async def start_conversation(
        self,
        creator_id: UUID,
        participant_ids: list[UUID],
        *,
        kind: ConversationKindEnum | str | None = None,
        title: str | None = None,
        description: str | None = None,
    ) -> ConversationResponseSchema:
        """Create a conversation, or return the pair's existing one.

        The creator is always a participant — their id is merged into
        ``participant_ids`` — and takes the ``OWNER`` role in a group.

        A ``DIRECT`` conversation is **idempotent per pair**: asking
        twice for the same two people returns the conversation that
        already exists. Two threads between the same two people is a
        state the user cannot repair from the UI, and it is what happens
        whenever two clients open the same chat at once.

        Args:
            creator_id (UUID): The user starting the conversation.
            participant_ids (list[UUID]): The other users to add.
            kind (ConversationKindEnum | str | None): Direct thread or
                group. ``None`` infers it from the headcount — up to two
                people is a direct thread, more is a group — which is
                what a caller that never heard of the distinction
                means, and keeps the pre-``kind`` behaviour intact.
                Asking for ``DIRECT`` **explicitly** with any other
                headcount is refused.
            title (str | None): Group title.
            description (str | None): Group subject text.

        Returns:
            ConversationResponseSchema: The created — or existing —
            conversation.

        Raises:
            ValidationException: When a direct conversation is asked for
                with anything other than exactly two distinct people.
        """
        member_ids = {creator_id, *participant_ids}
        inferred = kind is None
        resolved = (
            ConversationKindEnum.DIRECT
            if inferred and len(member_ids) <= 2
            else ConversationKindEnum.GROUP
            if inferred
            else ConversationKindEnum(kind)
        )
        if resolved is ConversationKindEnum.DIRECT:
            if not inferred and len(member_ids) != 2:
                raise ValidationException(
                    message="a direct conversation needs exactly two people",
                    details={"participants": sorted(str(i) for i in member_ids)},
                    field="participant_ids",
                )
            existing = await self._find_direct(member_ids)
            if existing is not None:
                return await self._conversation_response(existing)

        conversation = await self.conversations.add(
            self.conversations.model(
                kind=resolved,
                title=title,
                description=description,
                created_by=creator_id,
            ),
        )
        now = utcnow()
        for user_id in sorted(member_ids, key=str):
            await self.participants.add(
                self.participants.model(
                    conversation_id=conversation.id,
                    user_id=user_id,
                    role=(
                        ParticipantRoleEnum.OWNER
                        if user_id == creator_id
                        and resolved is ConversationKindEnum.GROUP
                        else ParticipantRoleEnum.MEMBER
                    ),
                    joined_at=now,
                ),
            )
        if resolved is ConversationKindEnum.GROUP:
            await self._system_message(
                conversation.id,
                actor_id=creator_id,
                event=SystemEventEnum.CONVERSATION_CREATED,
                user_ids=sorted(member_ids - {creator_id}, key=str),
            )
        return await self._conversation_response(conversation)

    async def is_participant(self, conversation_id: UUID, user_id: UUID) -> bool:
        """Return whether ``user_id`` is an **active** member.

        Someone who left keeps their row — old messages still have to
        resolve a sender name — so membership is ``left_at IS NULL``,
        not mere existence of the row.

        Args:
            conversation_id (UUID): The conversation to check.
            user_id (UUID): The user to check.

        Returns:
            bool: ``True`` when the user may read and post.
        """
        row = await self._membership(conversation_id, user_id)
        return row is not None and row.left_at is None

    async def list_conversations(
        self,
        user_id: UUID,
        *,
        include_archived: bool = False,
    ) -> list[ConversationResponseSchema]:
        """Return the conversations ``user_id`` is in, newest first.

        Pinned threads come first, then by newest message. Returns ``[]``
        when the user is in none, per the SDK collection convention.

        Args:
            user_id (UUID): The user whose conversations to list.
            include_archived (bool): Whether archived threads are
                included.

        Returns:
            list[ConversationResponseSchema]: The user's conversations,
            each carrying that user's ``unread_count``.
        """
        memberships = [
            row
            for row in await self.participants.list(filters={"user_id": user_id})
            if row.left_at is None and (include_archived or not row.is_archived)
        ]
        if not memberships:
            return []
        by_conversation = {row.conversation_id: row for row in memberships}
        rows = await self.conversations.list(
            filters={"id": list(by_conversation)},
        )
        responses: list[ConversationResponseSchema] = []
        for row in rows:
            membership = by_conversation[row.id]
            response = await self._conversation_response(row)
            response.unread_count = await self._unread_count(row.id, membership)
            responses.append(response)
        responses.sort(
            key=lambda item: (
                not by_conversation[item.id].is_pinned,
                -(item.last_message_at or item.created_at).timestamp(),
            ),
        )
        return responses

    async def add_attachment(
        self,
        uploader_id: UUID,
        *,
        storage_key: str,
        filename: str = "",
        mime_type: str = "application/octet-stream",
        size_bytes: int = 0,
        thumbnail_key: str | None = None,
        width: int | None = None,
        height: int | None = None,
        duration_ms: int | None = None,
        waveform: list[int] | None = None,
    ) -> AttachmentResponseSchema:
        """Record an uploaded file as an unclaimed attachment of its uploader.

        The first half of the two-step upload: call it once the bytes are
        stored, hand the returned ``id`` back to the uploader, and let the
        uploader name it in ``MessageCreateSchema.attachment_ids``. The row
        is written with ``uploader_id`` set, so :meth:`post_message` claims
        it only for a message **sent by that same user** — anyone else who
        learns the id gets the same ``404`` as for an id that does not
        exist.

        Writing the row yourself works too, as long as it carries
        ``uploader_id``; a row without one is claimable by any sender.

        Args:
            uploader_id (UUID): The user who uploaded the file.
            storage_key (str): Storage key of the stored file — a key,
                never a URL.
            filename (str): Original filename, shown for documents.
            mime_type (str): Type sniffed from the bytes, not the
                client's claim.
            size_bytes (int): Size of the stored object.
            thumbnail_key (str | None): Key of the generated preview.
            width (int | None): Pixel width, for image and video.
            height (int | None): Pixel height, for image and video.
            duration_ms (int | None): Duration, for audio, voice and
                video.
            waveform (list[int] | None): Normalized amplitude buckets
                (0-100) for a voice note.

        Returns:
            AttachmentResponseSchema: The stored row; its ``id`` is what
            the uploader posts.

        Raises:
            ValidationException: When the service was built without an
                attachment repository.
        """
        if self.attachments is None:
            raise ValidationException(
                message="this chat service was built without an attachment "
                "repository, so it cannot store attachments",
                field="attachments",
            )
        row = await self.attachments.add(
            self.attachments.model(
                uploader_id=uploader_id,
                storage_key=storage_key,
                filename=filename,
                mime_type=mime_type,
                size_bytes=size_bytes,
                thumbnail_key=thumbnail_key,
                width=width,
                height=height,
                duration_ms=duration_ms,
                waveform=waveform,
            ),
        )
        return AttachmentResponseSchema.model_validate(row)

    async def post_message(
        self,
        conversation_id: UUID,
        sender_id: UUID,
        data: MessageCreateSchema | str,
    ) -> MessageResponseSchema:
        """Persist a message and publish it, idempotently.

        A retry carrying the ``client_id`` of a message that was already
        stored returns that message — the same row, not a second copy.
        That is the whole reason the id exists: a ``POST`` whose ``201``
        is lost leaves the client unable to tell whether the message
        landed.

        The id is unique per **sender**, not per conversation, because
        that is the uniqueness the table can enforce. So reusing one in a
        different conversation is refused rather than answered: returning
        the stored message would hand back a row belonging to another
        thread, with a ``201``, while the message the caller actually
        sent was never written.

        Args:
            conversation_id (UUID): The target conversation.
            sender_id (UUID): The sending user.
            data (MessageCreateSchema | str): The payload. A bare string
                is accepted as the body of a text message, which is what
                the previous signature took.

        Returns:
            MessageResponseSchema: The persisted message.

        Raises:
            ValidationException: When the message would carry nothing —
                no body and no attachments — or names attachments while
                the service has no attachment repository.
            NotFoundException: When ``reply_to_id`` names a message that
                is not in this conversation, or one older than the
                sender's ``history_from`` — the reply stub carries an
                excerpt of the parent, so quoting it would hand a
                newcomer the backlog they were not given.
        """
        payload = MessageCreateSchema(body=data) if isinstance(data, str) else data
        if payload.client_id:
            existing = await self.messages.get_or_none(
                {"sender_id": sender_id, "client_id": payload.client_id},
            )
            if existing is not None:
                if existing.conversation_id != conversation_id:
                    raise ValidationException(
                        message="this client_id was already used for a message "
                        "in another conversation",
                        details={
                            "client_id": payload.client_id,
                            "conversation_id": str(existing.conversation_id),
                        },
                        field="client_id",
                    )
                return await self._message_response(existing)

        kind = MessageKindEnum(payload.kind)
        if (
            not payload.body
            and not payload.attachment_ids
            and kind is MessageKindEnum.TEXT
        ):
            raise ValidationException(
                message="a text message needs a body",
                field="body",
            )
        if payload.attachment_ids and self.attachments is None:
            raise ValidationException(
                message="this chat service was built without an attachment "
                "repository, so it cannot accept attachment_ids",
                field="attachment_ids",
            )
        if payload.reply_to_id is not None:
            parent = await self.messages.get_or_none({"id": payload.reply_to_id})
            membership = await self._membership(conversation_id, sender_id)
            hidden = (
                parent is not None
                and membership is not None
                and not self._can_see(membership, parent)
            )
            if parent is None or parent.conversation_id != conversation_id or hidden:
                raise NotFoundException(
                    message="the message being replied to is not in this conversation",
                    details={"reply_to_id": str(payload.reply_to_id)},
                    field="reply_to_id",
                )

        row = await self.messages.add(
            self.messages.model(
                conversation_id=conversation_id,
                sender_id=sender_id,
                kind=kind,
                body=payload.body,
                client_id=payload.client_id,
                reply_to_id=payload.reply_to_id,
                payload=payload.payload,
            ),
        )
        await self._claim_attachments(row, payload.attachment_ids)
        await self._touch_conversation(conversation_id, row)
        message = await self._message_response(row)
        await self._publish(conversation_id, "message", message)
        return message

    async def list_messages(
        self,
        conversation_id: UUID,
        *,
        user_id: UUID | None = None,
        page: int = 1,
        page_size: int = 20,
        ascending: bool = True,
        with_receipts: bool = False,
    ) -> OffsetPageDict[MessageResponseSchema]:
        """Return an offset page of a conversation's messages.

        When ``user_id`` is given, the page respects that participant's
        ``history_from`` — someone added to a group later does not
        inherit the backlog unless the product says so. That covers the
        derived copies too: a reply on the page that quotes a message
        older than ``history_from`` carries an empty excerpt.

        Args:
            conversation_id (UUID): The conversation to page.
            user_id (UUID | None): The reader, for ``history_from``.
            page (int): 1-indexed page number.
            page_size (int): Messages per page.
            ascending (bool): Oldest-first when ``True`` (chat order).
            with_receipts (bool): Attach delivery/read counts to each
                message.

        Returns:
            OffsetPageDict[MessageResponseSchema]: ``items`` (mapped
            :class:`MessageResponseSchema`), ``total``, ``page``,
            ``page_size`` and ``pages``.

        Raises:
            ValidationException: When ``page`` or ``page_size`` is below
                ``1``. A zero page size divided by zero inside the page
                count, and a negative one became ``LIMIT -1``, which
                SQLite reads as "no limit" and answers with the whole
                history.
        """
        if page < 1:
            raise ValidationException(message="page must be at least 1", field="page")
        if page_size < 1:
            raise ValidationException(
                message="page_size must be at least 1",
                field="page_size",
            )
        filters: dict[str, Any] = {"conversation_id": conversation_id}
        membership: Any | None = None
        if user_id is not None:
            membership = await self._membership(conversation_id, user_id)
            if membership is not None and membership.history_from is not None:
                filters["created_at__gte"] = membership.history_from
        result = await self.messages.paginate(
            filters=filters,
            order_by="created_at",
            page=page,
            page_size=page_size,
            ascending=ascending,
        )
        items = await self._message_responses(
            result["items"],
            with_receipts=with_receipts,
            reader=membership,
        )
        return {**result, "items": items}


__all__: list[str] = [
    "PARTICIPANT_REMOVED_EVENT",
    "ChatMessageLike",
    "ChatService",
]
