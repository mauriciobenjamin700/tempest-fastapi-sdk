"""Wire types of the legal documents module."""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from tempest_fastapi_sdk.schemas.base import BaseSchema


class LegalDocumentSchema(BaseSchema):
    """One version of one document.

    Attributes:
        kind (str): Document type.
        version (int): Version number.
        published_at (datetime): When it was published.
        content (str): The Markdown text, without the file's header.
        content_sha256 (str): SHA-256 of ``content`` in UTF-8.
    """

    kind: str = Field(title="Type", description="Document type.", examples=["terms"])
    version: int = Field(
        ge=1, title="Version", description="Version number.", examples=[2]
    )
    published_at: datetime = Field(
        title="Published at", description="When this version was published."
    )
    content: str = Field(title="Text", description="The text, in Markdown.")
    content_sha256: str = Field(
        title="SHA-256", description="Digest of the text in UTF-8, hexadecimal."
    )


class LegalAcceptRequestSchema(BaseSchema):
    """What the user accepted, as the client showed it.

    Attributes:
        version (int | None): The version on the screen. Sent, it must
            still be the current one.
    """

    version: int | None = Field(
        default=None,
        ge=1,
        title="Version",
        description="The version the user read; refused when it is not current.",
        examples=[2],
    )


class LegalAcceptanceSchema(BaseSchema):
    """An acceptance, as its owner reads it.

    Attributes:
        kind (str): Document type.
        version (int): Version accepted.
        content_sha256 (str): Digest of the text accepted.
        accepted_at (datetime): When it was accepted the first time.
    """

    kind: str = Field(title="Type", description="Document type.", examples=["terms"])
    version: int = Field(title="Version", description="Version accepted.", examples=[2])
    content_sha256: str = Field(
        title="SHA-256", description="Digest of the text accepted."
    )
    accepted_at: datetime = Field(title="Accepted at", description="When.")


class LegalStatusItemSchema(BaseSchema):
    """Where a user stands on one document.

    Attributes:
        kind (str): Document type.
        current_version (int): Version in force.
        accepted_version (int | None): Latest version accepted.
        accepted_at (datetime | None): When that was.
        pending (bool): Whether the version in force was not accepted.
    """

    kind: str = Field(title="Type", description="Document type.", examples=["terms"])
    current_version: int = Field(
        title="Current version", description="Version in force.", examples=[2]
    )
    accepted_version: int | None = Field(
        default=None,
        title="Accepted version",
        description="Latest version accepted.",
        examples=[None, 1],
    )
    accepted_at: datetime | None = Field(
        default=None, title="Accepted at", description="When that was."
    )
    pending: bool = Field(
        title="Pending", description="The version in force was not accepted."
    )


class LegalStatusSchema(BaseSchema):
    """Where a user stands on every document.

    Attributes:
        items (list[LegalStatusItemSchema]): One per document type.
        pending (bool): Whether any of them is pending.
    """

    items: list[LegalStatusItemSchema] = Field(
        default_factory=list, title="Documents", description="One per type."
    )
    pending: bool = Field(
        title="Pending", description="Whether any document is waiting for the user."
    )


__all__: list[str] = [
    "LegalAcceptRequestSchema",
    "LegalAcceptanceSchema",
    "LegalDocumentSchema",
    "LegalStatusItemSchema",
    "LegalStatusSchema",
]
