"""Membership and settings operations of ``ChatService``.

Adding and removing participants, roles, the conversation's own settings and
each member's preferences live in a private base class so
:mod:`tempest_fastapi_sdk.chat.service` stays under the repository's file-size
ceiling; :class:`ChatService` inherits them unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from tempest_fastapi_sdk.chat.constants import (
    ConversationKindEnum,
    ParticipantRoleEnum,
    SystemEventEnum,
)
from tempest_fastapi_sdk.chat.schemas import (
    ConversationResponseSchema,
    ParticipantResponseSchema,
)
from tempest_fastapi_sdk.exceptions.forbidden import ForbiddenException
from tempest_fastapi_sdk.exceptions.validation import ValidationException
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from datetime import datetime


from tempest_fastapi_sdk.chat._service_core import _ChatServiceCore

PARTICIPANT_REMOVED_EVENT: str = "participant.removed"
"""SSE event published when a member leaves or is removed.

Its ``data`` is the :class:`ParticipantResponseSchema` of the row that
just got its ``left_at``. The chat router's stream reads it to close the
connections of the user it names: their membership ended, so the
conversation's channel must stop reaching them.
"""


class _ChatMembersMixin(_ChatServiceCore):
    """Read a conversation and manage who is in it and how."""

    async def get_conversation(
        self,
        conversation_id: UUID,
    ) -> ConversationResponseSchema:
        """Return a single conversation by id.

        Args:
            conversation_id (UUID): The conversation id.

        Returns:
            ConversationResponseSchema: The conversation, with its
            participants.

        Raises:
            AppException: The repository's not-found exception when no
                conversation matches.
        """
        conversation = await self.conversations.get_by_id(conversation_id)
        return await self._conversation_response(conversation)

    async def add_participants(
        self,
        conversation_id: UUID,
        actor_id: UUID,
        user_ids: list[UUID],
        *,
        share_history: bool = False,
    ) -> ConversationResponseSchema:
        """Add members to a group and post the system notice.

        A member who joins does **not** inherit the backlog by default:
        ``history_from`` is stamped at the moment they join, so the group
        decides what a newcomer can read rather than the absence of a
        column deciding it.

        Args:
            conversation_id (UUID): The group.
            actor_id (UUID): Who is adding; must be admin or owner.
            user_ids (list[UUID]): Who to add.
            share_history (bool): Hand over the whole backlog instead.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the actor may not add members.
            ValidationException: When the conversation is a direct
                thread.
        """
        conversation = await self.conversations.get_by_id(conversation_id)
        if ConversationKindEnum(conversation.kind) is ConversationKindEnum.DIRECT:
            raise ValidationException(
                message="a direct conversation cannot take more participants",
            )
        await self._require_admin(conversation_id, actor_id)
        now = utcnow()
        added: list[UUID] = []
        for user_id in user_ids:
            existing = await self._membership(conversation_id, user_id)
            if existing is not None and existing.left_at is None:
                continue
            if existing is not None:
                existing.left_at = None
                existing.joined_at = now
                existing.history_from = None if share_history else now
                await self.participants.update(existing)
            else:
                await self.participants.add(
                    self.participants.model(
                        conversation_id=conversation_id,
                        user_id=user_id,
                        role=ParticipantRoleEnum.MEMBER,
                        joined_at=now,
                        history_from=None if share_history else now,
                    ),
                )
            added.append(user_id)
        if added:
            await self._system_message(
                conversation_id,
                actor_id=actor_id,
                event=SystemEventEnum.PARTICIPANTS_ADDED,
                user_ids=added,
            )
        return await self.get_conversation(conversation_id)

    async def remove_participant(
        self,
        conversation_id: UUID,
        actor_id: UUID,
        user_id: UUID,
    ) -> ConversationResponseSchema:
        """Remove a member, keeping their row as a tombstone.

        After the system notice, a ``participant.removed`` event carrying
        the membership row is published on the conversation's channel;
        :func:`~tempest_fastapi_sdk.chat.make_chat_router` closes the
        removed user's open streams when it sees one naming them.

        Args:
            conversation_id (UUID): The group.
            actor_id (UUID): Who is removing; must be admin or owner.
            user_id (UUID): Who to remove.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the actor may not remove members,
                or the target is the owner.
        """
        await self._require_admin(conversation_id, actor_id)
        membership = await self._require_membership(conversation_id, user_id)
        if ParticipantRoleEnum(membership.role) is ParticipantRoleEnum.OWNER:
            raise ForbiddenException(message="the owner cannot be removed")
        membership.left_at = utcnow()
        await self.participants.update(membership)
        await self._system_message(
            conversation_id,
            actor_id=actor_id,
            event=SystemEventEnum.PARTICIPANT_REMOVED,
            user_ids=[user_id],
        )
        await self._publish(
            conversation_id,
            PARTICIPANT_REMOVED_EVENT,
            ParticipantResponseSchema.model_validate(membership),
        )
        return await self.get_conversation(conversation_id)

    async def leave(
        self,
        conversation_id: UUID,
        user_id: UUID,
    ) -> ConversationResponseSchema:
        """Leave a conversation on your own.

        Publishes the same ``participant.removed`` event as
        :meth:`remove_participant`, so the leaver's open streams close
        too.

        Args:
            conversation_id (UUID): The conversation to leave.
            user_id (UUID): Who is leaving.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the user is not an active member.
        """
        membership = await self._require_membership(conversation_id, user_id)
        membership.left_at = utcnow()
        await self.participants.update(membership)
        await self._system_message(
            conversation_id,
            actor_id=user_id,
            event=SystemEventEnum.PARTICIPANT_LEFT,
            user_ids=[user_id],
        )
        await self._publish(
            conversation_id,
            PARTICIPANT_REMOVED_EVENT,
            ParticipantResponseSchema.model_validate(membership),
        )
        return await self.get_conversation(conversation_id)

    async def set_role(
        self,
        conversation_id: UUID,
        actor_id: UUID,
        user_id: UUID,
        role: ParticipantRoleEnum | str,
    ) -> ParticipantResponseSchema:
        """Promote or demote a participant.

        Roles form a hierarchy. An admin may promote a member to admin;
        only the owner may grant ``OWNER``, change an owner's role or
        change another admin's role. Without that rule an admin could
        demote the owner, take ``OWNER`` for themselves and then remove
        the creator, which :meth:`remove_participant` alone refuses.

        Args:
            conversation_id (UUID): The group.
            actor_id (UUID): Who is changing it; must be admin or owner.
            user_id (UUID): Whose role changes.
            role (ParticipantRoleEnum | str): The new role.

        Returns:
            ParticipantResponseSchema: The updated membership.

        Raises:
            ForbiddenException: When the actor may not change roles, or
                is an admin trying to grant ``OWNER`` or to change the
                role of an admin or the owner (themselves included).
        """
        actor = await self._require_admin(conversation_id, actor_id)
        membership = await self._require_membership(conversation_id, user_id)
        new_role = ParticipantRoleEnum(role)
        actor_is_owner = ParticipantRoleEnum(actor.role) is ParticipantRoleEnum.OWNER
        target_is_member = (
            ParticipantRoleEnum(membership.role) is ParticipantRoleEnum.MEMBER
        )
        if not actor_is_owner and (
            not target_is_member or new_role is ParticipantRoleEnum.OWNER
        ):
            raise ForbiddenException(
                message="only the owner can grant ownership or change the "
                "role of an admin or the owner",
                details={"conversation_id": str(conversation_id)},
            )
        membership.role = new_role
        await self.participants.update(membership)
        await self._system_message(
            conversation_id,
            actor_id=actor_id,
            event=SystemEventEnum.ROLE_CHANGED,
            user_ids=[user_id],
            extra={"role": str(ParticipantRoleEnum(role))},
        )
        return ParticipantResponseSchema.model_validate(membership)

    async def update_conversation(
        self,
        conversation_id: UUID,
        actor_id: UUID,
        *,
        title: str | None = None,
        description: str | None = None,
    ) -> ConversationResponseSchema:
        """Edit a group's title or description.

        Args:
            conversation_id (UUID): The group.
            actor_id (UUID): Who is editing; must be admin or owner.
            title (str | None): New title, when given.
            description (str | None): New description, when given.

        Returns:
            ConversationResponseSchema: The updated conversation.

        Raises:
            ForbiddenException: When the actor may not edit the group.
        """
        await self._require_admin(conversation_id, actor_id)
        conversation = await self.conversations.get_by_id(conversation_id)
        if title is not None:
            conversation.title = title
            await self.conversations.update(conversation)
            await self._system_message(
                conversation_id,
                actor_id=actor_id,
                event=SystemEventEnum.TITLE_CHANGED,
                extra={"title": title},
            )
        if description is not None:
            conversation.description = description
            await self.conversations.update(conversation)
            await self._system_message(
                conversation_id,
                actor_id=actor_id,
                event=SystemEventEnum.DESCRIPTION_CHANGED,
            )
        return await self.get_conversation(conversation_id)

    async def set_preferences(
        self,
        conversation_id: UUID,
        user_id: UUID,
        *,
        is_pinned: bool | None = None,
        is_archived: bool | None = None,
        muted_until: datetime | None = None,
    ) -> ParticipantResponseSchema:
        """Change this user's own view of a conversation.

        Pin, archive and mute live on the membership row, so they apply
        to one inbox. Written on the conversation they would mute the
        thread for everyone in it.

        Args:
            conversation_id (UUID): The conversation.
            user_id (UUID): Whose preferences change.
            is_pinned (bool | None): Pin or unpin.
            is_archived (bool | None): Archive or unarchive.
            muted_until (datetime | None): Mute until this instant.

        Returns:
            ParticipantResponseSchema: The updated membership row.

        Raises:
            ForbiddenException: When the user is not an active member.
        """
        membership = await self._require_membership(conversation_id, user_id)
        if is_pinned is not None:
            membership.is_pinned = is_pinned
        if is_archived is not None:
            membership.is_archived = is_archived
        if muted_until is not None:
            membership.muted_until = muted_until
        await self.participants.update(membership)
        return ParticipantResponseSchema.model_validate(membership)
