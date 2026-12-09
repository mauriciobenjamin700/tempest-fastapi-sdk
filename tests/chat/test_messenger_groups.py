"""Group conversations: members, roles, system messages and preferences.

Part of the messenger suite (see ``_messenger_support``), which pins the
decisions a messenger gets wrong when each service takes them alone.
"""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.chat import (
    ChatService,
    MessageCreateSchema,
    MessageKindEnum,
    ParticipantRoleEnum,
    SystemEventEnum,
)
from tempest_fastapi_sdk.exceptions import (
    ForbiddenException,
)
from tests.chat._messenger_support import (
    _People,
)


class TestGroups:
    """Roles, leaving, and the backlog a newcomer does not inherit."""

    async def test_creator_owns_the_group(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno, carla = person(), person(), person()

        conversation = await service.start_conversation(ana, [bruno, carla])

        owner = next(p for p in conversation.participants if p.user_id == ana)
        member = next(p for p in conversation.participants if p.user_id == bruno)
        assert owner.role == ParticipantRoleEnum.OWNER
        assert member.role == ParticipantRoleEnum.MEMBER

    async def test_a_member_cannot_add_people(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])

        with pytest.raises(ForbiddenException):
            await service.add_participants(conversation.id, bruno, [person()])

    async def test_a_newcomer_does_not_inherit_the_backlog(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="antes"),
        )
        newcomer = person()

        await service.add_participants(conversation.id, ana, [newcomer])
        await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="depois"),
        )

        page = await service.list_messages(conversation.id, user_id=newcomer)
        bodies = [item.body for item in page["items"]]
        assert "antes" not in bodies
        assert "depois" in bodies

    async def test_share_history_hands_over_the_backlog(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="antes"),
        )
        newcomer = person()

        await service.add_participants(
            conversation.id,
            ana,
            [newcomer],
            share_history=True,
        )

        page = await service.list_messages(conversation.id, user_id=newcomer)
        assert "antes" in [item.body for item in page["items"]]

    async def test_leaving_keeps_the_row(
        self, service: ChatService, person: _People
    ) -> None:
        """Old messages still have to resolve a sender name."""
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])

        await service.leave(conversation.id, bruno)

        row = await service.participants.get_or_none(
            {"conversation_id": conversation.id, "user_id": bruno},
        )
        assert row is not None
        assert row.left_at is not None
        assert await service.is_participant(conversation.id, bruno) is False

    async def test_the_owner_cannot_be_removed(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        await service.set_role(conversation.id, ana, bruno, ParticipantRoleEnum.ADMIN)

        with pytest.raises(ForbiddenException):
            await service.remove_participant(conversation.id, bruno, ana)


class TestSystemMessages:
    """A notice the client renders from structured data, not from prose."""

    async def test_creating_a_group_posts_a_system_message(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()

        conversation = await service.start_conversation(ana, [bruno, carla])

        page = await service.list_messages(conversation.id)
        notice = page["items"][0]
        assert notice.kind == MessageKindEnum.SYSTEM
        assert notice.payload is not None
        assert notice.payload["event"] == SystemEventEnum.CONVERSATION_CREATED
        assert notice.payload["actor_id"] == str(ana)

    async def test_leaving_names_who_left(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])

        await service.leave(conversation.id, bruno)

        page = await service.list_messages(conversation.id)
        notice = page["items"][-1]
        assert notice.payload is not None
        assert notice.payload["event"] == SystemEventEnum.PARTICIPANT_LEFT
        assert notice.payload["user_ids"] == [str(bruno)]

    async def test_a_direct_thread_gets_no_notice(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()

        conversation = await service.start_conversation(ana, [bruno])

        assert (await service.list_messages(conversation.id))["total"] == 0


class TestPreferences:
    """Pin, archive and mute belong to one inbox, not to the thread."""

    async def test_archiving_hides_it_from_one_side_only(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])

        await service.set_preferences(conversation.id, ana, is_archived=True)

        assert await service.list_conversations(ana) == []
        assert [c.id for c in await service.list_conversations(bruno)] == [
            conversation.id,
        ]

    async def test_pinned_threads_sort_first(
        self, service: ChatService, person: _People
    ) -> None:
        ana = person()
        older = await service.start_conversation(ana, [person()])
        newer = await service.start_conversation(ana, [person()])
        await service.post_message(newer.id, ana, MessageCreateSchema(body="novo"))
        await service.set_preferences(older.id, ana, is_pinned=True)

        listed = await service.list_conversations(ana)

        assert [c.id for c in listed] == [older.id, newer.id]

    async def test_archived_can_be_asked_for(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        await service.set_preferences(conversation.id, ana, is_archived=True)

        listed = await service.list_conversations(ana, include_archived=True)

        assert [c.id for c in listed] == [conversation.id]
