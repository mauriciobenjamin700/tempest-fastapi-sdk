"""Shared state and private helpers of ``ChatService``.

Membership checks, message composition, attachment claiming and SSE
publishing live in a private base class that every part of the service
builds on, so :mod:`tempest_fastapi_sdk.chat.service` stays under the
repository's file-size ceiling.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from tempest_fastapi_sdk.chat.constants import (
    ConversationKindEnum,
    MessageKindEnum,
    ParticipantRoleEnum,
    SystemEventEnum,
)
from tempest_fastapi_sdk.chat.schemas import (
    REPLY_EXCERPT_LENGTH,
    AttachmentResponseSchema,
    ConversationResponseSchema,
    MessageResponseSchema,
    ParticipantResponseSchema,
    ReactionSummarySchema,
    ReceiptCountsSchema,
    ReplyPreviewSchema,
)
from tempest_fastapi_sdk.exceptions.forbidden import ForbiddenException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException

if TYPE_CHECKING:
    from datetime import datetime

    from tempest_fastapi_sdk.db.repository import BaseRepository
    from tempest_fastapi_sdk.sse import SSEBroker


class ChatMessageLike(Protocol):
    """The three attributes :meth:`ChatService.receipt_counts` reads.

    Declared as read-only properties so concrete subclasses of
    :class:`~tempest_fastapi_sdk.chat.BaseMessageModel`,
    :class:`~tempest_fastapi_sdk.chat.MessageResponseSchema`, and
    lightweight test doubles are all accepted.
    """

    @property
    def conversation_id(self) -> UUID:
        """Return the owning conversation's identifier."""
        ...

    @property
    def sender_id(self) -> UUID:
        """Return the sender's user identifier."""
        ...

    @property
    def created_at(self) -> datetime:
        """Return when the message was created."""
        ...


class _ChatServiceCore:
    """Repositories, broker and the private helpers every operation shares.

    Attributes:
        conversations (BaseRepository[Any]): Conversation table.
        participants (BaseRepository[Any]): Participant join table.
        messages (BaseRepository[Any]): Message table.
        attachments (BaseRepository[Any] | None): Attachment table.
        reactions (BaseRepository[Any] | None): Reaction table.
        broker (SSEBroker | None): Optional SSE fan-out.
    """

    conversations: BaseRepository[Any]
    participants: BaseRepository[Any]
    messages: BaseRepository[Any]
    attachments: BaseRepository[Any] | None
    reactions: BaseRepository[Any] | None
    broker: SSEBroker | None

    async def _find_direct(self, member_ids: set[UUID]) -> Any | None:
        """Return the existing direct conversation for a pair, if any.

        Args:
            member_ids (set[UUID]): The two user ids.

        Returns:
            Any | None: The conversation row, or ``None``.
        """
        rows = await self.participants.list(
            filters={"user_id": sorted(member_ids, key=str)},
        )
        counts: dict[UUID, set[UUID]] = {}
        for row in rows:
            counts.setdefault(row.conversation_id, set()).add(row.user_id)
        candidates = [cid for cid, users in counts.items() if users == member_ids]
        if not candidates:
            return None
        conversations = await self.conversations.list(
            filters={"id": candidates, "kind": ConversationKindEnum.DIRECT},
        )
        return conversations[0] if conversations else None

    async def _membership(self, conversation_id: UUID, user_id: UUID) -> Any | None:
        """Return the participant row for a pair, active or not.

        Args:
            conversation_id (UUID): The conversation.
            user_id (UUID): The user.

        Returns:
            Any | None: The row, or ``None`` when they were never in it.
        """
        return await self.participants.get_or_none(
            {"conversation_id": conversation_id, "user_id": user_id},
        )

    async def _require_membership(self, conversation_id: UUID, user_id: UUID) -> Any:
        """Return the active participant row or refuse.

        Args:
            conversation_id (UUID): The conversation.
            user_id (UUID): The user.

        Returns:
            Any: The participant row.

        Raises:
            ForbiddenException: When the user is not an active member.
        """
        row = await self._membership(conversation_id, user_id)
        if row is None or row.left_at is not None:
            raise ForbiddenException(
                message="not a participant of this conversation",
                details={"conversation_id": str(conversation_id)},
            )
        return row

    async def _visible_message(self, message_id: UUID, user_id: UUID) -> Any:
        """Return a message row the user may see, or the repository's 404.

        Visibility is the rule the history page already applied: the user
        is an **active** participant of the message's conversation, and
        the message is not older than their ``history_from``. Every path
        that takes a bare message id goes through here, because the id
        alone is not a capability — whoever learns one must not read the
        body, touch the reactions or copy the files of a conversation
        they are not in.

        A message the user may not see raises exactly what a missing one
        raises — the repository's configured not-found exception with its
        configured message — so the refusal is not an oracle for which
        ids exist.

        Args:
            message_id (UUID): The message being acted on.
            user_id (UUID): The acting user.

        Returns:
            Any: The message row.

        Raises:
            AppException: The message repository's not-found exception
                when the message does not exist or is not visible to
                ``user_id``.
        """
        row = await self.messages.get_or_none({"id": message_id})
        if row is None:
            self.messages._raise_not_found()
        membership = await self._membership(row.conversation_id, user_id)
        if not self._can_see(membership, row):
            self.messages._raise_not_found()
        return row

    @staticmethod
    def _can_see(membership: Any | None, message: Any) -> bool:
        """Return whether a participant row grants sight of a message.

        Args:
            membership (Any | None): The user's participant row in the
                message's conversation, or ``None``.
            message (Any): The message row.

        Returns:
            bool: ``True`` for an active member whose ``history_from``
            does not start after the message.
        """
        if membership is None or membership.left_at is not None:
            return False
        history_from = membership.history_from
        return history_from is None or message.created_at >= history_from

    async def _unread_count(self, conversation_id: UUID, membership: Any) -> int:
        """Count messages past this participant's read watermark.

        What *you* sent is never unread for you, so the sender's own
        messages are excluded — otherwise the badge lights up on the
        thread the moment you post in it, which is the one place a user
        is certain nothing is unread.

        Args:
            conversation_id (UUID): The conversation.
            membership (Any): That user's participant row.

        Returns:
            int: How many messages they have not read.
        """
        filters: dict[str, Any] = {
            "conversation_id": conversation_id,
            "sender_id__ne": membership.user_id,
        }
        if membership.last_read_at is not None:
            filters["created_at__gt"] = membership.last_read_at
        if membership.history_from is not None:
            filters["created_at__gte"] = membership.history_from
        return await self.messages.count(filters=filters)

    async def _conversation_response(
        self,
        conversation: Any,
    ) -> ConversationResponseSchema:
        """Build the response for one conversation row.

        Args:
            conversation (Any): The conversation row.

        Returns:
            ConversationResponseSchema: With participants attached.
        """
        response = ConversationResponseSchema.model_validate(conversation)
        rows = await self.participants.list(
            filters={"conversation_id": conversation.id},
        )
        response.participants = [
            ParticipantResponseSchema.model_validate(row) for row in rows
        ]
        return response

    async def _claim_attachments(self, message: Any, ids: list[UUID]) -> None:
        """Attach already-uploaded files to a freshly posted message.

        Upload and post are two calls on purpose: a 40 MB video that
        fails on the last byte must not take the caption with it, and a
        retried post must not re-send the file.

        A row that records its uploader is claimable only by a message
        from that uploader. Someone else naming the id gets the same
        ``404`` as for an id that does not exist, so the answer does not
        confirm that the file is there. A row with ``uploader_id`` still
        ``NULL`` — written before the column existed, or by an upload path
        that does not fill it — keeps the previous rule and is claimable by
        any sender: that is the transition window, and it closes once no
        such row is left unclaimed.

        Args:
            message (Any): The message row that claims them.
            ids (list[UUID]): Attachment ids, in render order.

        Raises:
            NotFoundException: When an id names no unclaimed attachment,
                or one uploaded by someone other than the sender.
        """
        if not ids or self.attachments is None:
            return
        for position, attachment_id in enumerate(ids):
            row = await self.attachments.get_or_none({"id": attachment_id})
            foreign = (
                row is not None
                and row.uploader_id is not None
                and row.uploader_id != message.sender_id
            )
            if row is None or row.message_id is not None or foreign:
                raise NotFoundException(
                    message="unknown or already claimed attachment",
                    details={"attachment_id": str(attachment_id)},
                    field="attachment_ids",
                )
            row.message_id = message.id
            row.position = position
            await self.attachments.update(row)

    async def _touch_conversation(self, conversation_id: UUID, message: Any) -> None:
        """Move the conversation's denormalized newest-message pointer.

        Args:
            conversation_id (UUID): The conversation to move.
            message (Any): The message that moved it.
        """
        conversation = await self.conversations.get_or_none({"id": conversation_id})
        if conversation is None:
            return
        conversation.last_message_at = message.created_at
        conversation.last_message_id = message.id
        await self.conversations.update(conversation)

    async def _key_in_use(self, key: str) -> bool:
        """Return whether any attachment row still references a storage key.

        Checked against both columns, because a key recorded as one
        row's file may be another's thumbnail.

        Args:
            key (str): The storage key.

        Returns:
            bool: ``True`` when some row still points at ``key``.
        """
        if self.attachments is None:
            return False
        for column in ("storage_key", "thumbnail_key"):
            if await self.attachments.count(filters={column: key}):
                return True
        return False

    async def _copy_attachments(self, source_id: UUID, target_id: UUID) -> None:
        """Point a forwarded message at the same stored files.

        A forward of an image that carried no attachment row renders as
        a media message with no media — the kind survives the copy and
        the file does not. New rows reference the **same**
        ``storage_key``: forwarding copies the message, never the bytes.

        Args:
            source_id (UUID): The message being forwarded.
            target_id (UUID): The copy that must carry the same files.
        """
        if self.attachments is None:
            return
        for item in await self.attachments.list(filters={"message_id": source_id}):
            await self.attachments.add(
                self.attachments.model(
                    message_id=target_id,
                    uploader_id=item.uploader_id,
                    position=item.position,
                    storage_key=item.storage_key,
                    thumbnail_key=item.thumbnail_key,
                    filename=item.filename,
                    mime_type=item.mime_type,
                    size_bytes=item.size_bytes,
                    width=item.width,
                    height=item.height,
                    duration_ms=item.duration_ms,
                    waveform=item.waveform,
                ),
            )

    def _compose_receipts(
        self,
        message: ChatMessageLike,
        members: list[Any],
    ) -> ReceiptCountsSchema:
        """Count receipts from participant rows already loaded.

        Args:
            message (ChatMessageLike): The message row or response.
            members (list[Any]): Every participant row of its
                conversation, sender included — it is filtered here.

        Returns:
            ReceiptCountsSchema: Delivered / read / total counts.
        """
        rows = [row for row in members if row.user_id != message.sender_id]
        delivered = sum(
            1
            for row in rows
            if row.last_delivered_at is not None
            and row.last_delivered_at >= message.created_at
        )
        read = sum(
            1
            for row in rows
            if row.last_read_at is not None and row.last_read_at >= message.created_at
        )
        return ReceiptCountsSchema(delivered=delivered, read=read, total=len(rows))

    async def _message_responses(
        self,
        rows: Sequence[Any],
        *,
        with_receipts: bool = False,
        reader: Any | None = None,
    ) -> list[MessageResponseSchema]:
        """Build the responses for a whole page in a fixed number of queries.

        Resolving each message on its own is four queries per row — its
        attachments, its reactions, the parent it quotes and (with
        receipts) the participant list. Measured on a 20-message page
        that was **42 statements**; batched it is four, whatever the page
        size, because every lookup is one ``IN`` over the page's ids.

        Args:
            rows (Sequence[Any]): The message rows of one page, all from
                the same conversation.
            with_receipts (bool): Attach delivery/read counts.
            reader (Any | None): The reading participant's row, whose
                ``history_from`` blanks the excerpt of a quoted parent
                older than it; ``None`` applies no reader limit.

        Returns:
            list[MessageResponseSchema]: The responses, in input order.
        """
        if not rows:
            return []
        ids = [row.id for row in rows]
        attachments: dict[UUID, list[Any]] = {}
        if self.attachments is not None:
            for item in await self.attachments.list(filters={"message_id": ids}):
                attachments.setdefault(item.message_id, []).append(item)
        reactions: dict[UUID, list[Any]] = {}
        if self.reactions is not None:
            for item in await self.reactions.list(filters={"message_id": ids}):
                reactions.setdefault(item.message_id, []).append(item)
        parent_ids = [row.reply_to_id for row in rows if row.reply_to_id is not None]
        parents: dict[UUID, Any] = {}
        if parent_ids:
            for parent in await self.messages.list(filters={"id": parent_ids}):
                parents[parent.id] = parent
        members: list[Any] = []
        if with_receipts:
            members = await self.participants.list(
                filters={"conversation_id": rows[0].conversation_id},
            )
        return [
            self._compose_message(
                row,
                attachments=attachments.get(row.id, []),
                reactions=reactions.get(row.id, []),
                parent=parents.get(row.reply_to_id),
                members=members if with_receipts else None,
                reader=reader,
            )
            for row in rows
        ]

    def _compose_message(
        self,
        row: Any,
        *,
        attachments: list[Any],
        reactions: list[Any],
        parent: Any | None,
        members: list[Any] | None,
        reader: Any | None = None,
    ) -> MessageResponseSchema:
        """Assemble one response from rows already in memory.

        Args:
            row (Any): The message row.
            attachments (list[Any]): Its attachment rows.
            reactions (list[Any]): Its reaction rows.
            parent (Any | None): The message it quotes, if any.
            members (list[Any] | None): Participant rows, when receipts
                were asked for.
            reader (Any | None): The reading participant's row, for the
                reply excerpt; ``None`` applies no reader limit.

        Returns:
            MessageResponseSchema: The complete response.
        """
        message = MessageResponseSchema.model_validate(row)
        message.reply_to = self._compose_reply_preview(
            row.reply_to_id, parent, reader=reader
        )
        if self.attachments is not None:
            message.attachments = [
                AttachmentResponseSchema.model_validate(item)
                for item in sorted(attachments, key=lambda item: item.position)
            ]
        if self.reactions is not None:
            message.reactions = self._compose_reactions(reactions)
        if members is not None:
            message.receipts = self._compose_receipts(row, members)
        return message

    async def _message_response(
        self,
        row: Any,
        *,
        with_receipts: bool = False,
    ) -> MessageResponseSchema:
        """Build the full response for one message row.

        Args:
            row (Any): The message row.
            with_receipts (bool): Whether to attach receipt counts.

        Returns:
            MessageResponseSchema: With reply stub, attachments and
            reactions resolved.
        """
        attachments: list[Any] = []
        if self.attachments is not None:
            attachments = list(
                await self.attachments.list(filters={"message_id": row.id}),
            )
        reactions: list[Any] = []
        if self.reactions is not None:
            reactions = list(await self.reactions.list(filters={"message_id": row.id}))
        parent = (
            None
            if row.reply_to_id is None
            else await self.messages.get_or_none({"id": row.reply_to_id})
        )
        members: list[Any] | None = None
        if with_receipts:
            members = await self.participants.list(
                filters={"conversation_id": row.conversation_id},
            )
        return self._compose_message(
            row,
            attachments=attachments,
            reactions=reactions,
            parent=parent,
            members=members,
        )

    def _compose_reply_preview(
        self,
        reply_to_id: UUID | None,
        parent: Any | None,
        *,
        reader: Any | None = None,
    ) -> ReplyPreviewSchema | None:
        """Build the stub a reply quotes, from a row already loaded.

        A revoked parent yields an empty excerpt with ``revoked=True``:
        deleting the quoted message has to delete the quote too, or the
        text survives inside every reply to it. A parent older than the
        reader's ``history_from`` yields an empty excerpt too: a member
        who joined without the backlog must not read it through a reply
        an older member wrote.

        Args:
            reply_to_id (UUID | None): The quoted message's id.
            parent (Any | None): That message's row, when it still
                exists.
            reader (Any | None): The reading participant's row; ``None``
                applies no reader limit.

        Returns:
            ReplyPreviewSchema | None: The stub, or ``None``.
        """
        if reply_to_id is None or parent is None:
            return None
        revoked = parent.revoked_at is not None
        history_from = None if reader is None else reader.history_from
        hidden = history_from is not None and parent.created_at < history_from
        return ReplyPreviewSchema(
            id=parent.id,
            sender_id=parent.sender_id,
            kind=MessageKindEnum(parent.kind),
            excerpt="" if revoked or hidden else parent.body[:REPLY_EXCERPT_LENGTH],
            revoked=revoked,
            created_at=parent.created_at,
        )

    def _compose_reactions(self, rows: list[Any]) -> list[ReactionSummarySchema]:
        """Group reaction rows by emoji.

        Args:
            rows (list[Any]): The reaction rows of one message.

        Returns:
            list[ReactionSummarySchema]: One entry per emoji, most
            reacted first.
        """
        grouped: dict[str, list[UUID]] = {}
        for row in rows:
            grouped.setdefault(row.emoji, []).append(row.user_id)
        summaries = [
            ReactionSummarySchema(emoji=emoji, count=len(users), user_ids=users)
            for emoji, users in grouped.items()
        ]
        summaries.sort(key=lambda item: (-item.count, item.emoji))
        return summaries

    async def _system_message(
        self,
        conversation_id: UUID,
        *,
        actor_id: UUID,
        event: SystemEventEnum,
        user_ids: list[UUID] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> MessageResponseSchema:
        """Post a ``SYSTEM`` notice with a structured payload.

        The client renders from ``payload`` — so the notice is localized
        and the names are links — and the ``body`` the server writes is
        the fallback for push and search, never the primary form.

        Args:
            conversation_id (UUID): Where to post it.
            actor_id (UUID): Who caused the event.
            event (SystemEventEnum): What happened.
            user_ids (list[UUID] | None): Who it happened to.
            extra (dict[str, Any] | None): Event-specific extras.

        Returns:
            MessageResponseSchema: The posted notice.
        """
        payload: dict[str, Any] = {
            "event": str(event),
            "actor_id": str(actor_id),
            "user_ids": [str(user_id) for user_id in (user_ids or [])],
        }
        if extra:
            payload.update(extra)
        row = await self.messages.add(
            self.messages.model(
                conversation_id=conversation_id,
                sender_id=actor_id,
                kind=MessageKindEnum.SYSTEM,
                body=str(event),
                payload=payload,
            ),
        )
        await self._touch_conversation(conversation_id, row)
        message = await self._message_response(row)
        await self._publish(conversation_id, "message", message)
        return message

    async def _require_admin(self, conversation_id: UUID, user_id: UUID) -> Any:
        """Return the participant row when it may administer the group.

        Args:
            conversation_id (UUID): The group.
            user_id (UUID): The acting user.

        Returns:
            Any: The participant row.

        Raises:
            ForbiddenException: When the user is only a member.
        """
        membership = await self._require_membership(conversation_id, user_id)
        if ParticipantRoleEnum(membership.role) is ParticipantRoleEnum.MEMBER:
            raise ForbiddenException(
                message="only an admin or the owner can do that",
                details={"conversation_id": str(conversation_id)},
            )
        return membership

    async def _publish(self, conversation_id: UUID, event: str, data: Any) -> None:
        """Publish one change to the conversation's SSE channel.

        Args:
            conversation_id (UUID): The channel.
            event (str): The SSE event name.
            data (Any): A schema to serialize.
        """
        if self.broker is None:
            return
        await self.broker.publish(
            str(conversation_id),
            data=data.model_dump(mode="json"),
            event=event,
        )
