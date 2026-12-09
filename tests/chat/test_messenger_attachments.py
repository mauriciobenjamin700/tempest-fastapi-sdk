"""Attachments: claiming an upload, who owns it, and what a revoke keeps.

Part of the messenger suite (see ``_messenger_support``), which pins the
decisions a messenger gets wrong when each service takes them alone.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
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
    _Conversation,
    _Message,
    _Participant,
    _People,
    _upload,
)


class TestAttachments:
    """Upload and post are two calls, so a failed upload loses no caption."""

    async def test_claiming_sets_message_and_position(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        first = await _upload(service, key="a.jpg")
        second = await _upload(service, key="b.jpg")

        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                body="álbum",
                kind=MessageKindEnum.IMAGE,
                attachment_ids=[second.id, first.id],
            ),
        )

        assert [a.storage_key for a in message.attachments] == ["b.jpg", "a.jpg"]
        assert [a.position for a in message.attachments] == [0, 1]

    async def test_an_already_claimed_file_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await _upload(service)
        await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE, attachment_ids=[attachment.id]
            ),
        )

        with pytest.raises(NotFoundException):
            await service.post_message(
                conversation.id,
                ana,
                MessageCreateSchema(
                    kind=MessageKindEnum.IMAGE,
                    attachment_ids=[attachment.id],
                ),
            )

    async def test_a_media_message_needs_no_body(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await _upload(service)

        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE, attachment_ids=[attachment.id]
            ),
        )

        assert message.body == ""

    async def test_an_empty_text_message_is_refused(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])

        with pytest.raises(ValidationException):
            await service.post_message(
                conversation.id,
                ana,
                MessageCreateSchema(body=""),
            )


class TestAttachmentOwnership:
    """An unclaimed attachment belongs to whoever uploaded it.

    Between the upload and the post, the attachment id was the only thing
    tying the file to anyone, so a leaked id let any participant attach
    somebody else's file to their own message (#317).
    """

    async def test_add_attachment_records_the_uploader(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana = person()

        attachment = await service.add_attachment(
            ana,
            storage_key="uploads/foto.jpg",
            filename="foto.jpg",
            mime_type="image/jpeg",
            size_bytes=42,
        )

        assert service.attachments is not None
        row = await service.attachments.get_or_none({"id": attachment.id})
        assert row is not None
        assert row.uploader_id == ana
        assert row.message_id is None
        assert attachment.storage_key == "uploads/foto.jpg"
        assert attachment.size_bytes == 42

    async def test_the_uploader_claims_it(
        self, service: ChatService, person: _People
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await service.add_attachment(ana, storage_key="a.jpg")

        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE, attachment_ids=[attachment.id]
            ),
        )

        assert [a.id for a in message.attachments] == [attachment.id]

    async def test_another_sender_gets_the_unknown_id_404(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await service.add_attachment(ana, storage_key="ana.jpg")
        unknown = uuid4()

        with pytest.raises(NotFoundException) as foreign:
            await service.post_message(
                conversation.id,
                bruno,
                MessageCreateSchema(
                    kind=MessageKindEnum.IMAGE,
                    attachment_ids=[attachment.id],
                ),
            )
        with pytest.raises(NotFoundException) as missing:
            await service.post_message(
                conversation.id,
                bruno,
                MessageCreateSchema(
                    kind=MessageKindEnum.IMAGE, attachment_ids=[unknown]
                ),
            )

        assert foreign.value.status_code == 404
        assert foreign.value.message == missing.value.message
        assert foreign.value.field == missing.value.field
        assert foreign.value.details == {"attachment_id": str(attachment.id)}
        assert missing.value.details == {"attachment_id": str(unknown)}

    async def test_a_refused_claim_leaves_the_file_to_its_uploader(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        attachment = await service.add_attachment(ana, storage_key="ana.jpg")
        with pytest.raises(NotFoundException):
            await service.post_message(
                conversation.id,
                bruno,
                MessageCreateSchema(
                    kind=MessageKindEnum.IMAGE,
                    attachment_ids=[attachment.id],
                ),
            )

        message = await service.post_message(
            conversation.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE, attachment_ids=[attachment.id]
            ),
        )

        assert [a.storage_key for a in message.attachments] == ["ana.jpg"]

    async def test_a_legacy_row_without_uploader_stays_claimable(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno = person(), person()
        conversation = await service.start_conversation(ana, [bruno])
        legacy = await _upload(service, key="legacy.jpg")
        assert legacy.uploader_id is None

        message = await service.post_message(
            conversation.id,
            bruno,
            MessageCreateSchema(kind=MessageKindEnum.IMAGE, attachment_ids=[legacy.id]),
        )

        assert [a.storage_key for a in message.attachments] == ["legacy.jpg"]

    async def test_a_forward_keeps_the_original_uploader(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, bruno, carla = person(), person(), person()
        first = await service.start_conversation(ana, [bruno])
        second = await service.start_conversation(bruno, [carla])
        attachment = await service.add_attachment(ana, storage_key="ana.jpg")
        original = await service.post_message(
            first.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE, attachment_ids=[attachment.id]
            ),
        )

        forwarded = await service.forward(original.id, bruno, [second.id])

        assert service.attachments is not None
        rows = await service.attachments.list(
            filters={"message_id": forwarded[0].id},
        )
        assert [row.uploader_id for row in rows] == [ana]

    async def test_add_attachment_needs_the_repository(
        self,
        session: AsyncSession,
        person: _People,
    ) -> None:
        service = ChatService(
            conversations=BaseRepository(session, model=_Conversation),
            participants=BaseRepository(session, model=_Participant),
            messages=BaseRepository(session, model=_Message),
        )

        with pytest.raises(ValidationException):
            await service.add_attachment(person(), storage_key="x.jpg")


class TestRevokeKeepsSharedFiles:
    """A forward points at the same key, so revoking one side orphans nothing."""

    async def _forwarded(
        self, service: ChatService, person: _People
    ) -> tuple[UUID, Any, Any]:
        """Post an image and forward it once.

        Args:
            service (ChatService): The service under test.

        Returns:
            tuple[UUID, Any, Any]: The sender, the original and the copy.
        """
        ana = person()
        source = await service.start_conversation(ana, [person()])
        target = await service.start_conversation(ana, [person()])
        attachment = await _upload(service, key="uploads/shared.jpg")
        original = await service.post_message(
            source.id,
            ana,
            MessageCreateSchema(
                kind=MessageKindEnum.IMAGE,
                attachment_ids=[attachment.id],
            ),
        )
        forwarded = await service.forward(original.id, ana, [target.id])
        return ana, original, forwarded[0]

    async def test_revoking_the_original_keeps_the_forwarded_file(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, original, copy = await self._forwarded(service, person)

        _tombstone, keys = await service.revoke_message(original.id, ana)

        assert keys == []
        assert service.attachments is not None
        rows = await service.attachments.list(filters={"message_id": copy.id})
        assert [row.storage_key for row in rows] == ["uploads/shared.jpg"]

    async def test_revoking_the_last_reference_reports_the_key(
        self,
        service: ChatService,
        person: _People,
    ) -> None:
        ana, original, copy = await self._forwarded(service, person)

        _first, first_keys = await service.revoke_message(original.id, ana)
        _second, second_keys = await service.revoke_message(copy.id, ana)

        assert first_keys == []
        assert second_keys == ["uploads/shared.jpg"]
