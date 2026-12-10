"""Tables and helpers the ``test_messenger_*`` modules share.

The messenger suite pins the nine decisions a messenger gets wrong when each
service takes them alone. The SDK shipped conversation, participant and
message with three columns between them, so every product rebuilt the rest —
and rebuilt it a little differently. What is pinned is not the plumbing but
the decisions: the watermark instead of a receipt row per reader, one
reaction per person, a revoke that actually clears the body, a direct
conversation that cannot exist twice for the same pair, and a reply stub that
dies with the message it quotes.

The suite was one file; it is split by theme to stay under the repository's
1000-line ceiling. The ``service`` and ``person`` fixtures built from these
tables live in ``tests/chat/conftest.py``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.chat import (
    ChatService,
    make_conversation_model,
    make_conversation_participant_model,
    make_message_attachment_model,
    make_message_model,
    make_message_reaction_model,
)
from tempest_fastapi_sdk.db import BaseUserModel


class _User(BaseUserModel):
    __tablename__ = "messenger_users"


_Conversation = make_conversation_model(
    tablename="messenger_conversations",
    class_name="_MessengerConversation",
)
_Participant = make_conversation_participant_model(
    conversation_table="messenger_conversations",
    user_table="messenger_users",
    tablename="messenger_participants",
    class_name="_MessengerParticipant",
)
_Message = make_message_model(
    conversation_table="messenger_conversations",
    user_table="messenger_users",
    tablename="messenger_messages",
    class_name="_MessengerMessage",
)
_Attachment = make_message_attachment_model(
    message_table="messenger_messages",
    tablename="messenger_attachments",
    class_name="_MessengerAttachment",
)
_Reaction = make_message_reaction_model(
    message_table="messenger_messages",
    user_table="messenger_users",
    tablename="messenger_reactions",
    class_name="_MessengerReaction",
)


def _service(session: AsyncSession) -> ChatService:
    """Build a service wired to every table.

    Args:
        session (AsyncSession): The suite's session.

    Returns:
        ChatService: The service under test.
    """
    return ChatService(
        conversations=BaseRepository(session, model=_Conversation),
        participants=BaseRepository(session, model=_Participant),
        messages=BaseRepository(session, model=_Message),
        attachments=BaseRepository(session, model=_Attachment),
        reactions=BaseRepository(session, model=_Reaction),
    )


_PEOPLE_PER_TEST: int = 12
"""Users seeded per test; above the most any single test asks for."""


class _People:
    """Hand out ids of users that already exist in the database.

    Every user id the chat tables store is a foreign key to
    ``messenger_users``, and the SQLite test engines enforce foreign keys,
    so a bare ``uuid4()`` as a sender or participant is an orphan the
    database refuses — as PostgreSQL would.
    """

    def __init__(self, ids: list[UUID]) -> None:
        """Initialize the pool.

        Args:
            ids (list[UUID]): Ids of users already flushed.
        """
        self._ids: list[UUID] = ids

    def __call__(self) -> UUID:
        """Return the next unused user id.

        Returns:
            UUID: An id with a row in ``messenger_users``.

        Raises:
            AssertionError: When the test asks for more users than seeded.
        """
        assert self._ids, f"raise _PEOPLE_PER_TEST above {_PEOPLE_PER_TEST}"
        return self._ids.pop(0)


async def _upload(service: ChatService, key: str = "a/b.jpg") -> Any:
    """Write an unclaimed attachment row, the way an upload endpoint does.

    Args:
        service (ChatService): The service under test.
        key (str): The storage key to record.

    Returns:
        Any: The attachment row, with ``message_id`` still ``None``.
    """
    assert service.attachments is not None
    return await service.attachments.add(
        service.attachments.model(
            storage_key=key,
            filename="b.jpg",
            mime_type="image/jpeg",
            size_bytes=10,
        ),
    )
