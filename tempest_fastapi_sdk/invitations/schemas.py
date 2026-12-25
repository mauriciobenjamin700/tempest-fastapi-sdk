"""What an invitation shows to whoever holds its link."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field, JsonValue

from tempest_fastapi_sdk.schemas.base import BaseSchema


class InvitationPreviewSchema(BaseSchema):
    """The public side of a pending invitation.

    Without its id, who invited, or any payload key the service did not name.

    Attributes:
        email (str): Invited address.
        expires_at (datetime): First instant it can no longer be accepted.
        payload (dict[str, JsonValue]): The payload keys named in the
            service's ``public_payload_keys``.
    """

    email: str = Field(
        title="E-mail",
        description="Invited address.",
        examples=["ana@example.com"],
    )
    expires_at: datetime = Field(
        title="Expires at",
        description="First instant the invitation can no longer be accepted.",
        examples=["2026-12-31T12:00:00Z"],
    )
    payload: dict[str, JsonValue] = Field(
        default_factory=dict,
        title="Payload",
        description="What the service chose to show before the accept.",
        examples=[{"team": "Finance"}],
    )


__all__: list[str] = [
    "InvitationPreviewSchema",
]
