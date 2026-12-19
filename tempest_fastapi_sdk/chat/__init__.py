"""Messenger building blocks — conversations, messages, media, receipts.

Reusable pieces over the SDK primitives (``BaseModel`` /
``BaseRepository`` / pagination / SSE): abstract tables + ``make_*``
factories, a :class:`ChatService`, and an opt-in
:func:`make_chat_router`. Import the pieces you need and mount the
router, or drive the service directly.

What the module owns is the set of decisions that go wrong the same way
in every product that takes them alone: read state as a **watermark** on
the participant rather than a receipt row per reader, **one** reaction
per person (replaced, not stacked), a client-generated ``client_id`` that
makes a retried send idempotent, a revoke that **clears** the body while
keeping the row so replies still have something to quote, and a direct
conversation that cannot be created twice for the same pair.

Names load on first access (PEP 562) through :func:`__getattr__`, so
importing this package does not import every submodule it re-exports:
the models, the service and the router load only when one of their names is
used, so the enums and the schemas import without SQLAlchemy. Type checkers
read the names from the ``TYPE_CHECKING`` block.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk._lazy import load_lazy_attribute

if TYPE_CHECKING:
    from tempest_fastapi_sdk.chat.constants import (
        ConversationKindEnum as ConversationKindEnum,
    )
    from tempest_fastapi_sdk.chat.constants import (
        MessageKindEnum as MessageKindEnum,
    )
    from tempest_fastapi_sdk.chat.constants import (
        ParticipantRoleEnum as ParticipantRoleEnum,
    )
    from tempest_fastapi_sdk.chat.constants import (
        SystemEventEnum as SystemEventEnum,
    )
    from tempest_fastapi_sdk.chat.models import (
        BaseConversationModel as BaseConversationModel,
    )
    from tempest_fastapi_sdk.chat.models import (
        BaseConversationParticipantModel as BaseConversationParticipantModel,
    )
    from tempest_fastapi_sdk.chat.models import (
        BaseMessageAttachmentModel as BaseMessageAttachmentModel,
    )
    from tempest_fastapi_sdk.chat.models import (
        BaseMessageModel as BaseMessageModel,
    )
    from tempest_fastapi_sdk.chat.models import (
        BaseMessageReactionModel as BaseMessageReactionModel,
    )
    from tempest_fastapi_sdk.chat.models import (
        make_conversation_model as make_conversation_model,
    )
    from tempest_fastapi_sdk.chat.models import (
        make_conversation_participant_model as make_conversation_participant_model,
    )
    from tempest_fastapi_sdk.chat.models import (
        make_message_attachment_model as make_message_attachment_model,
    )
    from tempest_fastapi_sdk.chat.models import (
        make_message_model as make_message_model,
    )
    from tempest_fastapi_sdk.chat.models import (
        make_message_reaction_model as make_message_reaction_model,
    )
    from tempest_fastapi_sdk.chat.router import (
        MEMBERSHIP_RECHECK_SECONDS as MEMBERSHIP_RECHECK_SECONDS,
    )
    from tempest_fastapi_sdk.chat.router import make_chat_router as make_chat_router
    from tempest_fastapi_sdk.chat.schemas import (
        FORWARD_TARGETS_MAX as FORWARD_TARGETS_MAX,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MESSAGE_ATTACHMENTS_MAX as MESSAGE_ATTACHMENTS_MAX,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MESSAGE_BODY_MAX_LENGTH as MESSAGE_BODY_MAX_LENGTH,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MESSAGES_PAGE_SIZE_MAX as MESSAGES_PAGE_SIZE_MAX,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        PARTICIPANT_IDS_MAX as PARTICIPANT_IDS_MAX,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        REPLY_EXCERPT_LENGTH as REPLY_EXCERPT_LENGTH,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        AttachmentResponseSchema as AttachmentResponseSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ConversationCreateSchema as ConversationCreateSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ConversationResponseSchema as ConversationResponseSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ConversationUpdateSchema as ConversationUpdateSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ForwardSchema as ForwardSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MarkReadSchema as MarkReadSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MessageCreateSchema as MessageCreateSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MessageEditSchema as MessageEditSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        MessageResponseSchema as MessageResponseSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ParticipantPreferencesSchema as ParticipantPreferencesSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ParticipantResponseSchema as ParticipantResponseSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ReactionCreateSchema as ReactionCreateSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ReactionSummarySchema as ReactionSummarySchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ReceiptCountsSchema as ReceiptCountsSchema,
    )
    from tempest_fastapi_sdk.chat.schemas import (
        ReplyPreviewSchema as ReplyPreviewSchema,
    )
    from tempest_fastapi_sdk.chat.service import (
        PARTICIPANT_REMOVED_EVENT as PARTICIPANT_REMOVED_EVENT,
    )
    from tempest_fastapi_sdk.chat.service import ChatMessageLike as ChatMessageLike
    from tempest_fastapi_sdk.chat.service import ChatService as ChatService

_LAZY_ATTRIBUTES: dict[str, str] = {
    "AttachmentResponseSchema": "tempest_fastapi_sdk.chat.schemas",
    "BaseConversationModel": "tempest_fastapi_sdk.chat.models",
    "BaseConversationParticipantModel": "tempest_fastapi_sdk.chat.models",
    "BaseMessageAttachmentModel": "tempest_fastapi_sdk.chat.models",
    "BaseMessageModel": "tempest_fastapi_sdk.chat.models",
    "BaseMessageReactionModel": "tempest_fastapi_sdk.chat.models",
    "ChatMessageLike": "tempest_fastapi_sdk.chat.service",
    "ChatService": "tempest_fastapi_sdk.chat.service",
    "ConversationCreateSchema": "tempest_fastapi_sdk.chat.schemas",
    "ConversationKindEnum": "tempest_fastapi_sdk.chat.constants",
    "ConversationResponseSchema": "tempest_fastapi_sdk.chat.schemas",
    "ConversationUpdateSchema": "tempest_fastapi_sdk.chat.schemas",
    "FORWARD_TARGETS_MAX": "tempest_fastapi_sdk.chat.schemas",
    "ForwardSchema": "tempest_fastapi_sdk.chat.schemas",
    "make_chat_router": "tempest_fastapi_sdk.chat.router",
    "make_conversation_model": "tempest_fastapi_sdk.chat.models",
    "make_conversation_participant_model": "tempest_fastapi_sdk.chat.models",
    "make_message_attachment_model": "tempest_fastapi_sdk.chat.models",
    "make_message_model": "tempest_fastapi_sdk.chat.models",
    "make_message_reaction_model": "tempest_fastapi_sdk.chat.models",
    "MarkReadSchema": "tempest_fastapi_sdk.chat.schemas",
    "MEMBERSHIP_RECHECK_SECONDS": "tempest_fastapi_sdk.chat.router",
    "MESSAGE_ATTACHMENTS_MAX": "tempest_fastapi_sdk.chat.schemas",
    "MESSAGE_BODY_MAX_LENGTH": "tempest_fastapi_sdk.chat.schemas",
    "MessageCreateSchema": "tempest_fastapi_sdk.chat.schemas",
    "MessageEditSchema": "tempest_fastapi_sdk.chat.schemas",
    "MessageKindEnum": "tempest_fastapi_sdk.chat.constants",
    "MessageResponseSchema": "tempest_fastapi_sdk.chat.schemas",
    "MESSAGES_PAGE_SIZE_MAX": "tempest_fastapi_sdk.chat.schemas",
    "PARTICIPANT_IDS_MAX": "tempest_fastapi_sdk.chat.schemas",
    "PARTICIPANT_REMOVED_EVENT": "tempest_fastapi_sdk.chat.service",
    "ParticipantPreferencesSchema": "tempest_fastapi_sdk.chat.schemas",
    "ParticipantResponseSchema": "tempest_fastapi_sdk.chat.schemas",
    "ParticipantRoleEnum": "tempest_fastapi_sdk.chat.constants",
    "ReactionCreateSchema": "tempest_fastapi_sdk.chat.schemas",
    "ReactionSummarySchema": "tempest_fastapi_sdk.chat.schemas",
    "ReceiptCountsSchema": "tempest_fastapi_sdk.chat.schemas",
    "REPLY_EXCERPT_LENGTH": "tempest_fastapi_sdk.chat.schemas",
    "ReplyPreviewSchema": "tempest_fastapi_sdk.chat.schemas",
    "SystemEventEnum": "tempest_fastapi_sdk.chat.constants",
}
"""Exported name → submodule that defines it, for :func:`__getattr__`."""

if not TYPE_CHECKING:

    def __getattr__(name: str) -> Any:
        """Import an exported name on first access and cache it.

        Defined only when not type checking: a module-level ``__getattr__``
        makes a checker type **every** unknown attribute as ``Any``, so a
        misspelled name would stop being an error in the consumer's code.
        Checkers read the names from the ``TYPE_CHECKING`` block instead.

        Args:
            name (str): The attribute being looked up.

        Returns:
            Any: The object the defining submodule exports under ``name``,
            or the submodule itself.

        Raises:
            AttributeError: When ``name`` is neither exported nor a
                submodule.
        """
        return load_lazy_attribute(__name__, name, _LAZY_ATTRIBUTES, globals())


def __dir__() -> list[str]:
    """List the exported names, loaded or not.

    Returns:
        list[str]: :data:`__all__` plus the module's own globals.
    """
    return sorted({*globals(), *__all__})


__all__: list[str] = [
    "FORWARD_TARGETS_MAX",
    "MEMBERSHIP_RECHECK_SECONDS",
    "MESSAGES_PAGE_SIZE_MAX",
    "MESSAGE_ATTACHMENTS_MAX",
    "MESSAGE_BODY_MAX_LENGTH",
    "PARTICIPANT_IDS_MAX",
    "PARTICIPANT_REMOVED_EVENT",
    "REPLY_EXCERPT_LENGTH",
    "AttachmentResponseSchema",
    "BaseConversationModel",
    "BaseConversationParticipantModel",
    "BaseMessageAttachmentModel",
    "BaseMessageModel",
    "BaseMessageReactionModel",
    "ChatMessageLike",
    "ChatService",
    "ConversationCreateSchema",
    "ConversationKindEnum",
    "ConversationResponseSchema",
    "ConversationUpdateSchema",
    "ForwardSchema",
    "MarkReadSchema",
    "MessageCreateSchema",
    "MessageEditSchema",
    "MessageKindEnum",
    "MessageResponseSchema",
    "ParticipantPreferencesSchema",
    "ParticipantResponseSchema",
    "ParticipantRoleEnum",
    "ReactionCreateSchema",
    "ReactionSummarySchema",
    "ReceiptCountsSchema",
    "ReplyPreviewSchema",
    "SystemEventEnum",
    "make_chat_router",
    "make_conversation_model",
    "make_conversation_participant_model",
    "make_message_attachment_model",
    "make_message_model",
    "make_message_reaction_model",
]
