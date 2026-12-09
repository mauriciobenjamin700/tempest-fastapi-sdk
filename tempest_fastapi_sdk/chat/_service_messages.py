"""Message operations of :class:`~tempest_fastapi_sdk.chat.service.ChatService`.

Editing, revoking, reacting, forwarding and the read watermarks live in a
private base class so :mod:`tempest_fastapi_sdk.chat.service` stays under the
repository's file-size ceiling; :class:`ChatService` inherits them unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from tempest_fastapi_sdk.chat.constants import (
    MessageKindEnum,
)
from tempest_fastapi_sdk.chat.schemas import (
    MessageResponseSchema,
    ParticipantResponseSchema,
    ReceiptCountsSchema,
)
from tempest_fastapi_sdk.exceptions.forbidden import ForbiddenException
from tempest_fastapi_sdk.exceptions.not_found import NotFoundException
from tempest_fastapi_sdk.exceptions.validation import ValidationException
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from datetime import datetime


from tempest_fastapi_sdk.chat._service_core import ChatMessageLike, _ChatServiceCore


class _ChatMessageOpsMixin(_ChatServiceCore):
    """Change one message, and move a member's read and delivery marks."""

    async def edit_message(
        self,
        message_id: UUID,
        editor_id: UUID,
        body: str,
    ) -> MessageResponseSchema:
        """Replace a message's body and stamp ``edited_at``.

        The editor must still be able to see the message — an active
        participant, within their ``history_from`` — so a sender who left
        the conversation can no longer rewrite what they said in it.

        Args:
            message_id (UUID): The message to edit.
            editor_id (UUID): Who is editing; must be the sender.
            body (str): The new text.

        Returns:
            MessageResponseSchema: The edited message.

        Raises:
            AppException: The message repository's not-found exception
                when the message is missing or not visible to the editor.
            ForbiddenException: When the editor is not the sender.
            ValidationException: When the message was already revoked.
        """
        row = await self._visible_message(message_id, editor_id)
        if row.sender_id != editor_id:
            raise ForbiddenException(message="only the sender can edit a message")
        if row.revoked_at is not None:
            raise ValidationException(
                message="a revoked message cannot be edited",
                field="body",
            )
        row.body = body
        row.edited_at = utcnow()
        await self.messages.update(row)
        message = await self._message_response(row)
        await self._publish(row.conversation_id, "message.edited", message)
        return message

    async def revoke_message(
        self,
        message_id: UUID,
        actor_id: UUID,
    ) -> tuple[MessageResponseSchema, list[str]]:
        """Delete a message for everyone, keeping it as a tombstone.

        The row survives so the thread keeps its shape and replies still
        have something to quote — but the body is **cleared**, not hidden
        behind a flag the next query forgets to filter, and the
        attachment rows go with it.

        A key is reported only when **no other attachment row** still
        references it. A forward points its copy at the same
        ``storage_key`` — it copies the row, never the bytes — so
        revoking the original must not hand the caller a key the
        forwarded copy still renders; the key is reported by whichever
        revoke removes its last reference.

        Args:
            message_id (UUID): The message to revoke.
            actor_id (UUID): Who is revoking; must be the sender, and
                still an active participant who can see the message.

        Returns:
            tuple[MessageResponseSchema, list[str]]: The tombstone, and
            the storage keys the caller must now delete from storage —
            the SDK does not own the bucket, and a key left behind is a
            file that outlives the message that justified it.

        Raises:
            AppException: The message repository's not-found exception
                when the message is missing or not visible to the actor.
            ForbiddenException: When the actor is not the sender.
        """
        row = await self._visible_message(message_id, actor_id)
        if row.sender_id != actor_id:
            raise ForbiddenException(message="only the sender can revoke a message")
        row.body = ""
        row.payload = None
        row.revoked_at = utcnow()
        await self.messages.update(row)

        orphaned: list[str] = []
        if self.attachments is not None:
            released: list[str] = []
            for attachment in await self.attachments.list(
                filters={"message_id": message_id},
            ):
                released.append(attachment.storage_key)
                if attachment.thumbnail_key:
                    released.append(attachment.thumbnail_key)
                await self.attachments.delete(attachment.id)
            for key in dict.fromkeys(released):
                if not await self._key_in_use(key):
                    orphaned.append(key)
        if self.reactions is not None:
            stale = await self.reactions.list(filters={"message_id": message_id})
            for reaction in stale:
                await self.reactions.delete(reaction.id)

        message = await self._message_response(row)
        await self._publish(row.conversation_id, "message.revoked", message)
        return message, orphaned

    async def react(
        self,
        message_id: UUID,
        user_id: UUID,
        emoji: str,
    ) -> MessageResponseSchema:
        """Set this user's reaction, replacing any previous one.

        One reaction per person: reacting again **replaces**. That is
        the ``(message_id, user_id)`` uniqueness — widening it to
        include the emoji is what turns a double-tap into two reactions.

        The reactor must be able to see the message: an active
        participant of its conversation, within their ``history_from``.

        Args:
            message_id (UUID): The message reacted to.
            user_id (UUID): Who is reacting.
            emoji (str): The emoji.

        Returns:
            MessageResponseSchema: The message, with reactions rebuilt.

        Raises:
            AppException: The message repository's not-found exception
                when the message is missing or not visible to the user.
            ValidationException: When the service has no reaction
                repository.
        """
        if self.reactions is None:
            raise ValidationException(
                message="this chat service was built without a reaction repository",
                field="emoji",
            )
        row = await self._visible_message(message_id, user_id)
        existing = await self.reactions.get_or_none(
            {"message_id": message_id, "user_id": user_id},
        )
        if existing is not None:
            existing.emoji = emoji
            await self.reactions.update(existing)
        else:
            await self.reactions.add(
                self.reactions.model(
                    message_id=message_id,
                    user_id=user_id,
                    emoji=emoji,
                ),
            )
        message = await self._message_response(row)
        await self._publish(row.conversation_id, "message.reaction", message)
        return message

    async def unreact(self, message_id: UUID, user_id: UUID) -> MessageResponseSchema:
        """Remove this user's reaction, if any.

        Args:
            message_id (UUID): The message.
            user_id (UUID): Who is un-reacting.

        Returns:
            MessageResponseSchema: The message, with reactions rebuilt.

        Raises:
            AppException: The message repository's not-found exception
                when the message is missing or not visible to the user.
            ValidationException: When the service has no reaction
                repository.
        """
        if self.reactions is None:
            raise ValidationException(
                message="this chat service was built without a reaction repository",
            )
        row = await self._visible_message(message_id, user_id)
        existing = await self.reactions.get_or_none(
            {"message_id": message_id, "user_id": user_id},
        )
        if existing is not None:
            await self.reactions.delete(existing.id)
        message = await self._message_response(row)
        await self._publish(row.conversation_id, "message.reaction", message)
        return message

    async def forward(
        self,
        message_id: UUID,
        sender_id: UUID,
        conversation_ids: list[UUID],
    ) -> list[MessageResponseSchema]:
        """Copy a message into other conversations.

        The copy carries ``forwarded_from_id`` and a ``forward_score``
        one higher than the original's, which is what lets a client
        label content that has travelled far.

        Args:
            message_id (UUID): The message to forward.
            sender_id (UUID): Who is forwarding.
            conversation_ids (list[UUID]): Where to forward it.

        Returns:
            list[MessageResponseSchema]: One message per target, in the
            order given. ``[]`` when no target was given.

        Raises:
            AppException: The message repository's not-found exception
                when the original is missing or not visible to the
                sender — forwarding copies the body and the attachment
                rows, so it is a read of the original.
            ForbiddenException: When the sender is not a participant of
                a target conversation.
        """
        original = await self._visible_message(message_id, sender_id)
        forwarded: list[MessageResponseSchema] = []
        for conversation_id in conversation_ids:
            await self._require_membership(conversation_id, sender_id)
            row = await self.messages.add(
                self.messages.model(
                    conversation_id=conversation_id,
                    sender_id=sender_id,
                    kind=MessageKindEnum(original.kind),
                    body=original.body,
                    payload=original.payload,
                    forwarded_from_id=original.id,
                    forward_score=original.forward_score + 1,
                ),
            )
            await self._copy_attachments(original.id, row.id)
            await self._touch_conversation(conversation_id, row)
            message = await self._message_response(row)
            await self._publish(conversation_id, "message", message)
            forwarded.append(message)
        return forwarded

    async def mark_read(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        message_id: UUID | None = None,
    ) -> ParticipantResponseSchema:
        """Move this participant's read watermark.

        One ``UPDATE`` on one row, not a receipt row per message per
        reader: in a group of 200 that would be 200 inserts per message.

        Args:
            conversation_id (UUID): The conversation being read.
            user_id (UUID): The reader.
            message_id (UUID | None): Read up to and including this
                message; ``None`` reads everything as of now.

        Returns:
            ParticipantResponseSchema: The updated membership row.

        Raises:
            ForbiddenException: When the user is not an active member.
            NotFoundException: When ``message_id`` is not in this
                conversation.
        """
        membership = await self._require_membership(conversation_id, user_id)
        read_at: datetime = utcnow()
        if message_id is not None:
            message = await self.messages.get_or_none({"id": message_id})
            if message is None or message.conversation_id != conversation_id:
                raise NotFoundException(
                    message="that message is not in this conversation",
                    details={"message_id": str(message_id)},
                    field="message_id",
                )
            read_at = message.created_at
            membership.last_read_message_id = message.id
        if membership.last_read_at is None or membership.last_read_at < read_at:
            membership.last_read_at = read_at
        delivered = membership.last_delivered_at
        if delivered is None or delivered < read_at:
            membership.last_delivered_at = read_at
        await self.participants.update(membership)
        response = ParticipantResponseSchema.model_validate(membership)
        await self._publish(conversation_id, "conversation.read", response)
        return response

    async def mark_delivered(
        self,
        conversation_id: UUID,
        user_id: UUID,
    ) -> ParticipantResponseSchema:
        """Move this participant's delivery watermark to now.

        Args:
            conversation_id (UUID): The conversation.
            user_id (UUID): The recipient whose client just connected.

        Returns:
            ParticipantResponseSchema: The updated membership row.

        Raises:
            ForbiddenException: When the user is not an active member.
        """
        membership = await self._require_membership(conversation_id, user_id)
        membership.last_delivered_at = utcnow()
        await self.participants.update(membership)
        return ParticipantResponseSchema.model_validate(membership)

    async def receipt_counts(self, message: ChatMessageLike) -> ReceiptCountsSchema:
        """Count who has received and read one message.

        Derived from the watermarks — a participant has read the message
        when ``last_read_at >= message.created_at`` — so there is no
        per-message, per-reader row to count.

        Args:
            message (ChatMessageLike): The message row or response carrying
                ``conversation_id``, ``sender_id``, and ``created_at``.

        Returns:
            ReceiptCountsSchema: Delivered / read / total counts,
            excluding the sender.
        """
        members = await self.participants.list(
            filters={"conversation_id": message.conversation_id},
        )
        return self._compose_receipts(message, list(members))
