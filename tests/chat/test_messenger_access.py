"""Who may reach a message: outsiders, former members and history bounds.

Part of the messenger suite (see ``_messenger_support``), which pins the
decisions a messenger gets wrong when each service takes them alone.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.chat import (
    ChatService,
    MessageCreateSchema,
    MessageKindEnum,
)
from tempest_fastapi_sdk.exceptions import (
    NotFoundException,
    ValidationException,
)
from tests.chat._messenger_support import (
    _People,
    _upload,
)


class TestAdversarial:
    """Four defects this module shipped with, each measured before the fix."""

    async def test_client_id_from_another_conversation_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """It used to answer 201 with the other thread's message.

        The id is unique per sender, so the lookup found the row from
        conversation A while the caller was posting into B: the response
        carried a foreign ``conversation_id`` and the message the caller
        actually sent was never written.
        """
        ana, bruno = person(), person()
        here = await service.start_conversation(ana, [bruno])
        there = await service.start_conversation(ana, [person()])
        await service.post_message(
            here.id,
            ana,
            MessageCreateSchema(body="primeira", client_id="k"),
        )

        with pytest.raises(ValidationException):
            await service.post_message(
                there.id,
                ana,
                MessageCreateSchema(body="segunda", client_id="k"),
            )

    async def test_the_same_conversation_stays_idempotent(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        payload = MessageCreateSchema(body="oi", client_id="k")

        first = await service.post_message(conversation.id, ana, payload)
        second = await service.post_message(conversation.id, ana, payload)

        assert first.id == second.id

    async def test_your_own_message_is_not_unread_for_you(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """The badge used to light up on the thread you just posted in."""
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        await service.post_message(conversation.id, ana, MessageCreateSchema(body="oi"))

        mine = await service.list_conversations(ana)
        theirs = await service.list_conversations(bruno)

        assert mine[0].unread_count == 0
        assert theirs[0].unread_count == 1

    async def test_forwarding_media_carries_the_files(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """A forwarded image used to arrive as a media message with no media."""
        ana = person()
        source = await service.start_conversation(ana, [person()])
        target = await service.start_conversation(ana, [person()])
        attachment = await _upload(service, key="uploads/original.jpg")
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE,
                attachment_ids=[attachment.id],
            ),
        )

        forwarded = await service.forward(original.id, ana, [target.id])

        assert len(forwarded[0].attachments) == 1
        assert forwarded[0].attachments[0].storage_key == "uploads/original.jpg"

    async def test_forwarding_copies_the_row_not_the_bytes(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """Both messages point at the same stored object."""
        ana = person()
        source = await service.start_conversation(ana, [person()])
        target = await service.start_conversation(ana, [person()])
        attachment = await _upload(service, key="uploads/one.jpg")
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE,
                attachment_ids=[attachment.id],
            ),
        )

        forwarded = await service.forward(original.id, ana, [target.id])

        assert service.attachments is not None
        rows = await service.attachments.list(
            filters={"storage_key": "uploads/one.jpg"}
        )
        assert len(rows) == 2
        assert {row.message_id for row in rows} == {original.id, forwarded[0].id}

    async def test_a_history_page_costs_a_fixed_number_of_queries(
        self,
        service: ChatService,
        session: AsyncSession,
        person: _People,
    ) -> None:
        """Measured at 42 statements for 20 messages before batching."""
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        for index in range(20):
            await service.post_message(
                conversation.id,
                ana,
                MessageCreateSchema(body=f"m{index}"),
            )

        statements: list[str] = []

        @event.listens_for(session.sync_session.get_bind(), "before_cursor_execute")
        def _record(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> None:
            statements.append(statement)

        page = await service.list_messages(conversation.id, page_size=20)

        assert len(page["items"]) == 20
        assert len(statements) <= 6, statements


class TestOutsiderCannotReachAMessage:
    """A message id is not a capability: every path checks the conversation.

    ``react``, ``unreact``, ``forward``, ``edit_message`` and
    ``revoke_message`` used to load the message by id alone, so anyone
    authenticated who learned an id got the full message back — body,
    attachments, storage keys — and wrote into a conversation they were
    never in. The refusal is the repository's own not-found, so an
    outsider cannot tell a hidden message from a missing one.
    """

    async def _message(self, service: ChatService, person: _People) -> Any:
        """Post one message between two people and return it.

        Args:
            service (ChatService): The service under test.

        Returns:
            Any: The posted message.
        """
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        return await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="segredo"),
        )

    async def test_an_outsider_cannot_react(
        self, service: ChatService, person: _People
    ) -> None:
        message = await self._message(service, person)

        with pytest.raises(NotFoundException):
            await service.react(message.id, person(), "👍")

        assert service.reactions is not None
        assert await service.reactions.list(filters={"message_id": message.id}) == []

    async def test_an_outsider_cannot_unreact(
        self, service: ChatService, person: _People
    ) -> None:
        message = await self._message(service, person)

        with pytest.raises(NotFoundException):
            await service.unreact(message.id, person())

    async def test_an_outsider_cannot_forward_the_source(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        message = await self._message(service, person)
        outsider = person()
        own = await service.start_conversation(outsider, [person()])

        with pytest.raises(NotFoundException):
            await service.forward(message.id, outsider, [own.id])

        page = await service.list_messages(own.id)
        assert page["total"] == 0

    async def test_an_outsider_cannot_edit(
        self, service: ChatService, person: _People
    ) -> None:
        message = await self._message(service, person)

        with pytest.raises(NotFoundException):
            await service.edit_message(message.id, person(), "mudado")

    async def test_an_outsider_cannot_revoke(
        self, service: ChatService, person: _People
    ) -> None:
        message = await self._message(service, person)

        with pytest.raises(NotFoundException):
            await service.revoke_message(message.id, person())

    async def test_the_refusal_matches_a_missing_message(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """Same class and message for hidden and missing: no existence oracle."""
        message = await self._message(service, person)
        outsider = person()

        with pytest.raises(NotFoundException) as hidden:
            await service.react(message.id, outsider, "👍")
        with pytest.raises(NotFoundException) as missing:
            await service.react(uuid4(), outsider, "👍")

        assert type(hidden.value) is type(missing.value)
        assert hidden.value.message == missing.value.message


class TestFormerMemberCannotReachAMessage:
    """Leaving ends write access to the old messages, not just to posting."""

    async def test_a_sender_who_left_cannot_edit(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        message = await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(body="oi"),
        )
        await service.leave(conversation.id, bruno)

        with pytest.raises(NotFoundException):
            await service.edit_message(message.id, bruno, "editado depois")

    async def test_a_sender_who_left_cannot_revoke(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        message = await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(body="oi"),
        )
        await service.leave(conversation.id, bruno)

        with pytest.raises(NotFoundException):
            await service.revoke_message(message.id, bruno)

    async def test_a_member_who_left_cannot_react(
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
        await service.leave(conversation.id, bruno)

        with pytest.raises(NotFoundException):
            await service.react(message.id, bruno, "👍")


class TestHistoryFromIsRespectedOutsideThePage:
    """The backlog a newcomer cannot page is also one they cannot touch."""

    async def _backlog(
        self, service: ChatService, person: _People
    ) -> tuple[Any, Any, UUID]:
        """Post a message, then add a newcomer without history.

        Args:
            service (ChatService): The service under test.

        Returns:
            tuple[Any, Any, UUID]: The conversation, the old message and
            the newcomer's id.
        """
        ana, bruno, carla = person(), person(), person()
        conversation = await service.start_conversation(ana, [bruno, carla])
        old = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(body="antes"),
        )
        newcomer = person()
        await service.add_participants(conversation.id, ana, [newcomer])
        return conversation, old, newcomer

    async def test_a_newcomer_cannot_react_to_the_backlog(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        _conversation, old, newcomer = await self._backlog(service, person)

        with pytest.raises(NotFoundException):
            await service.react(old.id, newcomer, "👍")

    async def test_a_newcomer_cannot_forward_the_backlog(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        _conversation, old, newcomer = await self._backlog(service, person)
        own = await service.start_conversation(newcomer, [person()])

        with pytest.raises(NotFoundException):
            await service.forward(old.id, newcomer, [own.id])

    async def test_a_newcomer_cannot_quote_the_backlog(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        """The reply stub carries an excerpt, so quoting would leak the body."""
        conversation, old, newcomer = await self._backlog(service, person)

        with pytest.raises(NotFoundException):
            await service.post_message(
                conversation.id,
                newcomer,
                MessageCreateSchema(body="citando", reply_to_id=old.id),
            )

    async def test_a_newcomer_can_react_to_what_came_after(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        conversation, _old, newcomer = await self._backlog(service, person)
        fresh = await service.post_message(
            conversation.id,
            newcomer,
            MessageCreateSchema(body="cheguei"),
        )

        updated = await service.react(fresh.id, newcomer, "👍")

        assert [(r.emoji, r.count) for r in updated.reactions] == [("👍", 1)]
