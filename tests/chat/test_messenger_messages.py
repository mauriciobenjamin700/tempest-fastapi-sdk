"""Posting, replying, read watermarks, reactions, edits and forwards.

Part of the messenger suite (see ``_messenger_support``), which pins the
decisions a messenger gets wrong when each service takes them alone.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.chat import (
    ChatService,
    ConversationKindEnum,
    MessageCreateSchema,
    MessageKindEnum,
)
from tempest_fastapi_sdk.exceptions import (
    ForbiddenException,
    NotFoundException,
    ValidationException,
)
from tests.chat._messenger_support import (
    _Conversation,
    _Message,
    _Participant,
    _People,
    _upload,
)


class TestDirectIsIdempotent:
    """Two threads between the same two people is unrepairable in the UI."""

    async def test_same_pair_returns_the_same_conversation(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()

        first = await service.start_conversation(ana, [bruno])
        second = await service.start_conversation(bruno, [ana])

        assert first.id == second.id

    async def test_kind_is_inferred_from_the_headcount(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()

        pair = await service.start_conversation(ana, [bruno])
        group = await service.start_conversation(ana, [bruno, carla])

        assert pair.kind == ConversationKindEnum.DIRECT
        assert group.kind == ConversationKindEnum.GROUP

    async def test_explicit_direct_with_three_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        with pytest.raises(ValidationException):
            await service.start_conversation(
                person(),
                [person(), person()],
                kind=ConversationKindEnum.DIRECT,
            )

    async def test_a_group_is_never_deduplicated(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()

        first = await service.start_conversation(ana, [bruno, carla])
        second = await service.start_conversation(ana, [bruno, carla])

        assert first.id != second.id


class TestIdempotentSend:
    """A lost 201 must not become a duplicate message."""

    async def test_retry_with_the_same_client_id_returns_the_same_row(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        payload = MessageCreateSchema(body="oi", client_id="c-1")

        first = await service.post_message(conversation.id, ana, payload)
        second = await service.post_message(conversation.id, ana, payload)

        assert first.id == second.id
        page = await service.list_messages(conversation.id)
        assert page["total"] == 1

    async def test_a_different_sender_may_reuse_the_id(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """Uniqueness is per sender: clients pick ids independently."""
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])

        first = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi", client_id="c-1"),
        )
        second = await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(body="oi", client_id="c-1"),
        )

        assert first.id != second.id

    async def test_client_id_is_echoed_back(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])

        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi", client_id="c-9"),
        )

        assert message.client_id == "c-9"


class TestReplyStub:
    """The quote renders without a second round-trip — and dies with its parent."""

    async def test_reply_carries_an_excerpt(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        parent = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="mensagem original"),
        )

        reply = await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(body="resposta", reply_to_id=parent.id),
        )

        assert reply.reply_to is not None
        assert reply.reply_to.id == parent.id
        assert reply.reply_to.sender_id == ana
        assert reply.reply_to.excerpt == "mensagem original"
        assert reply.reply_to.revoked is False

    async def test_revoking_the_parent_empties_every_quote(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """Otherwise the deleted text survives inside each reply to it."""
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        parent = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="segredo"),
        )
        await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(body="resposta", reply_to_id=parent.id),
        )

        await service.revoke_message(parent.id, ana)

        page = await service.list_messages(conversation.id)
        reply = next(item for item in page["items"] if item.body == "resposta")
        assert reply.reply_to is not None
        assert reply.reply_to.revoked is True
        assert reply.reply_to.excerpt == ""
        assert "segredo" not in str(page["items"])

    async def test_replying_across_conversations_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        here = await service.start_conversation(ana, [bruno])
        there = await service.start_conversation(ana, [person()])
        elsewhere = await service.post_message(
            there.id,
            ana,
            MessageCreateSchema(body="outra conversa"),
        )

        with pytest.raises(NotFoundException):
            await service.post_message(
                here.id,
                ana,
                MessageCreateSchema(body="resposta", reply_to_id=elsewhere.id),
            )


class TestWatermarks:
    """Read state is one row per participant, not one per message per reader."""

    async def test_marking_read_moves_one_row(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="1"))
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="2"))

        membership = await service.mark_read(conversation.id, bruno)

        assert membership.last_read_at is not None
        rows = await service.participants.list(
            filters={"conversation_id": conversation.id},
        )
        assert len(rows) == 2

    async def test_unread_count_follows_the_watermark(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="1"))
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="2"))

        before = await service.list_conversations(bruno)
        await service.mark_read(conversation.id, bruno)
        after = await service.list_conversations(bruno)

        assert before[0].unread_count == 2
        assert after[0].unread_count == 0

    async def test_receipts_are_derived_not_stored(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="oi"))
        await service.mark_read(conversation.id, bruno)

        page = await service.list_messages(conversation.id, with_receipts=True)
        posted = next(
            item for item in page["items"] if item.kind == MessageKindEnum.TEXT
        )

        assert posted.receipts is not None
        assert posted.receipts.total == 2
        assert posted.receipts.read == 1
        assert posted.receipts.delivered == 1

    async def test_reading_up_to_a_message_does_not_read_later_ones(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        first = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="1"),
        )
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="2"))

        await service.mark_read(conversation.id, bruno, message_id=first.id)

        assert (await service.list_conversations(bruno))[0].unread_count == 1


class TestReactions:
    """One per person: reacting again replaces, never stacks."""

    async def test_reacting_twice_replaces(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        await service.react(message.id, bruno, "👍")
        updated = await service.react(message.id, bruno, "❤️")

        assert [(r.emoji, r.count) for r in updated.reactions] == [("❤️", 1)]

    async def test_two_people_group_under_one_emoji(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        await service.react(message.id, bruno, "👍")
        updated = await service.react(message.id, carla, "👍")

        assert updated.reactions[0].count == 2
        assert set(updated.reactions[0].user_ids) == {bruno, carla}

    async def test_unreacting_removes_it(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )
        await service.react(message.id, bruno, "👍")

        updated = await service.unreact(message.id, bruno)

        assert updated.reactions == []

    async def test_a_service_without_the_table_refuses_clearly(
        self,
        session: AsyncSession,
        person: _People,
    ) -> None:
        service = ChatService(
            conversations=BaseRepository(session, model=_Conversation),
            participants=BaseRepository(session, model=_Participant),
            messages=BaseRepository(session, model=_Message),
        )
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        with pytest.raises(ValidationException):
            await service.react(message.id, bruno, "👍")


class TestRevoke:
    """Delete for everyone: the row stays, the content does not."""

    async def test_body_is_cleared_not_flagged(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="apagar isto"),
        )

        tombstone, _keys = await service.revoke_message(message.id, ana)

        row = await service.messages.get_by_id(message.id)
        assert tombstone.body == ""
        assert row.body == ""
        assert row.revoked_at is not None

    async def test_attachments_are_returned_for_the_caller_to_delete(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await _upload(service, key="uploads/photo.jpg")
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                body="",
                kind=MessageKindEnum.IMAGE,
                attachment_ids=[attachment.id],
            ),
        )

        _tombstone, keys = await service.revoke_message(message.id, ana)

        assert keys == ["uploads/photo.jpg"]
        assert service.attachments is not None
        assert await service.attachments.list(filters={"message_id": message.id}) == []

    async def test_only_the_sender_may_revoke(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        with pytest.raises(ForbiddenException):
            await service.revoke_message(message.id, bruno)

    async def test_a_revoked_message_cannot_be_edited(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )
        await service.revoke_message(message.id, ana)

        with pytest.raises(ValidationException):
            await service.edit_message(message.id, ana, "de novo")


class TestForward:
    """A forward is a copy that remembers where it came from."""

    async def test_forwarding_increments_the_score(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        source = await service.start_conversation(ana, [bruno])
        target = await service.start_conversation(ana, [person()])
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(body="repassar"),
        )

        forwarded = await service.forward(original.id, ana, [target.id])

        assert len(forwarded) == 1
        assert forwarded[0].body == "repassar"
        assert forwarded[0].forwarded_from_id == original.id
        assert forwarded[0].forward_score == 1

    async def test_forwarding_a_forward_keeps_counting(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana = person()
        first = await service.start_conversation(ana, [person()])
        second = await service.start_conversation(ana, [person()])
        third = await service.start_conversation(ana, [person()])
        original = await service.post_message(
            first.id,
            ana,
            MessageCreateSchema(body="viral"),
        )

        once = await service.forward(original.id, ana, [second.id])
        twice = await service.forward(once[0].id, ana, [third.id])

        assert twice[0].forward_score == 2

    async def test_forwarding_into_a_conversation_you_left_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        source = await service.start_conversation(ana, [bruno])
        target = await service.start_conversation(bruno, [person()])
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        with pytest.raises(ForbiddenException):
            await service.forward(original.id, ana, [target.id])

    async def test_no_targets_forwards_nothing(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        source = await service.start_conversation(ana, [bruno])
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        assert await service.forward(original.id, ana, []) == []


class TestEdit:
    """Editing stamps the message so a client can label it."""

    async def test_edit_sets_edited_at(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="typo"),
        )

        edited = await service.edit_message(message.id, ana, "corrigido")

        assert edited.body == "corrigido"
        assert edited.edited_at is not None

    async def test_only_the_sender_may_edit(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="oi"),
        )

        with pytest.raises(ForbiddenException):
            await service.edit_message(message.id, bruno, "editado por outro")


class TestConversationOrdering:
    """The list is ordered by the denormalized pointer, not by a join."""

    async def test_last_message_at_moves_with_each_post(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana = person()
        first = await service.start_conversation(ana, [person()])
        second = await service.start_conversation(ana, [person()])
        await service.post_message(first.id, ana, MessageCreateSchema(body="a"))
        await service.post_message(second.id, ana, MessageCreateSchema(body="b"))
        await service.post_message(first.id, ana, MessageCreateSchema(body="c"))

        listed = await service.list_conversations(ana)

        assert [c.id for c in listed] == [first.id, second.id]
        assert listed[0].last_message_at is not None


class TestPageBounds:
    """A page size of zero divided by zero; a negative one read everything."""

    async def test_page_size_zero_is_refused(
        self, service: ChatService, person: _People
    ) -> None:
        conversation = await service.start_conversation(person(), [person()])

        with pytest.raises(ValidationException):
            await service.list_messages(conversation.id, page_size=0)

    async def test_negative_page_size_is_refused(
        self, service: ChatService, person: _People
    ) -> None:
        conversation = await service.start_conversation(person(), [person()])

        with pytest.raises(ValidationException):
            await service.list_messages(conversation.id, page_size=-1)

    async def test_page_zero_is_refused(
        self, service: ChatService, person: _People
    ) -> None:
        conversation = await service.start_conversation(person(), [person()])

        with pytest.raises(ValidationException):
            await service.list_messages(conversation.id, page=0)
