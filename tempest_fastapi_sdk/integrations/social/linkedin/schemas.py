"""Typed enums and Pydantic schemas for LinkedIn OAuth and Posts API.

Every hand-written enum inherits :class:`~tempest_fastapi_sdk.core.BaseStrEnum`
and ends in ``Enum`` so it survives ``BaseSchema``'s
``use_enum_values=True`` equality checks. Wire-name aliases use
``validation_alias`` and ``serialization_alias`` (never ``Field(alias=...)``)
so mypy, pyright and basedpyright agree on Python attribute names.
"""

from __future__ import annotations

import re

from pydantic import ConfigDict, Field, JsonValue, field_validator, model_validator

from tempest_fastapi_sdk.core.enums import BaseStrEnum
from tempest_fastapi_sdk.schemas.base import BaseSchema

_AUTHOR_URN_PATTERN: re.Pattern[str] = re.compile(
    r"^urn:li:(person|organization):[^\s/?#]+$"
)
_POST_URN_PATTERN: re.Pattern[str] = re.compile(
    r"^urn:li:[a-zA-Z][a-zA-Z0-9]*:[^\s/?#]+$"
)
_IMAGE_URN_PATTERN: re.Pattern[str] = re.compile(r"^urn:li:image:[^\s/?#]+$")


def _validate_author_urn(value: str) -> str:
    """Validate a LinkedIn member or organization URN.

    Args:
        value (str): Candidate URN (``urn:li:person:...`` or
            ``urn:li:organization:...``).

    Returns:
        str: Trimmed URN.

    Raises:
        ValueError: When ``value`` is not a well-formed person or
            organization URN, or contains path traversal segments.
    """
    normalized: str = value.strip()
    if ".." in normalized or not _AUTHOR_URN_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"invalid LinkedIn author URN {value!r}: expected "
            "'urn:li:person:<id>' or 'urn:li:organization:<id>'"
        )
    return normalized


def _validate_post_urn(value: str) -> str:
    """Validate a LinkedIn post URN for deletion or reference.

    Args:
        value (str): Candidate post URN (for example ``urn:li:share:...``
            or ``urn:li:ugcPost:...``).

    Returns:
        str: Trimmed post URN.

    Raises:
        ValueError: When ``value`` is not a well-formed LinkedIn URN or
            contains path traversal segments.
    """
    normalized: str = value.strip()
    if ".." in normalized or not _POST_URN_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"invalid LinkedIn post URN {value!r}: expected 'urn:li:<type>:<id>'"
        )
    return normalized


def _validate_image_urn(value: str) -> str:
    """Validate a LinkedIn image asset URN returned by ``/rest/images``.

    Args:
        value (str): Candidate image URN (``urn:li:image:...``).

    Returns:
        str: Trimmed image URN.

    Raises:
        ValueError: When ``value`` does not match ``urn:li:image:<id>``.
    """
    normalized: str = value.strip()
    if ".." in normalized or not _IMAGE_URN_PATTERN.fullmatch(normalized):
        raise ValueError(
            f"invalid LinkedIn image URN {value!r}: expected 'urn:li:image:<id>'"
        )
    return normalized


class LinkedInVisibilityEnum(BaseStrEnum):
    """Audience visibility for a LinkedIn post.

    Attributes:
        PUBLIC (str): Visible to anyone on or off LinkedIn.
        CONNECTIONS (str): Visible only to the author's connections.
    """

    PUBLIC = "PUBLIC"
    CONNECTIONS = "CONNECTIONS"


class LinkedInFeedDistributionEnum(BaseStrEnum):
    """Feed distribution target sent in ``distribution.feedDistribution``.

    Attributes:
        MAIN_FEED (str): Distribute the post in the main feed.
        NONE (str): Do not distribute in the feed (for example dark posts).
    """

    MAIN_FEED = "MAIN_FEED"
    NONE = "NONE"


class LinkedInLifecycleStateEnum(BaseStrEnum):
    """Lifecycle state sent in ``lifecycleState`` on ``POST /rest/posts``.

    Attributes:
        PUBLISHED (str): Publish immediately.
        DRAFT (str): Save as a draft without publishing.
    """

    PUBLISHED = "PUBLISHED"
    DRAFT = "DRAFT"


class LinkedInArticleContentSchema(BaseSchema):
    """External link preview card attached to a LinkedIn post.

    Attributes:
        source (str): Target article URL.
        title (str): Headline rendered on the preview card.
        description (str | None): Optional summary shown below the title.
        thumbnail (str | None): Optional uploaded image URN
            (``urn:li:image:...``) used as the card thumbnail.
    """

    source: str = Field(
        ...,
        min_length=1,
        description="Target article URL.",
    )
    title: str = Field(
        ...,
        min_length=1,
        description="Headline rendered on the article preview card.",
    )
    description: str | None = Field(
        default=None,
        description="Optional summary shown below the article title.",
    )
    thumbnail: str | None = Field(
        default=None,
        description="Optional LinkedIn image URN used as the card thumbnail.",
    )

    @field_validator("thumbnail")
    @classmethod
    def _check_thumbnail(cls, value: str | None) -> str | None:
        """Validate ``thumbnail`` when provided.

        Args:
            value (str | None): Candidate image URN.

        Returns:
            str | None: Validated URN or ``None``.
        """
        if value is None:
            return None
        return _validate_image_urn(value)

    def to_linkedin_payload(self) -> dict[str, JsonValue]:
        """Serialize into the ``content.article`` object LinkedIn expects.

        Returns:
            dict[str, JsonValue]: Wire dictionary with omitted ``None`` keys.
        """
        payload: dict[str, JsonValue] = {
            "source": self.source,
            "title": self.title,
        }
        if self.description is not None:
            payload["description"] = self.description
        if self.thumbnail is not None:
            payload["thumbnail"] = self.thumbnail
        return payload


class LinkedInMediaUploadSchema(BaseSchema):
    """Response payload of ``POST /rest/images?action=initializeUpload``.

    Attributes:
        upload_url (str): Pre-signed URL that accepts the binary ``PUT``.
        image_urn (str): Asset URN (``urn:li:image:...``) referenced in
            ``publish_post(..., media_urn=...)``.
        upload_url_expires_at (int | None): Expiration timestamp in epoch
            milliseconds, when returned by LinkedIn.
    """

    model_config = ConfigDict(populate_by_name=True)

    upload_url: str = Field(
        ...,
        min_length=1,
        validation_alias="uploadUrl",
        serialization_alias="uploadUrl",
        description="Pre-signed upload URL for the binary PUT step.",
    )
    image_urn: str = Field(
        ...,
        min_length=1,
        validation_alias="image",
        serialization_alias="image",
        description="LinkedIn image URN ready to attach to a post.",
    )
    upload_url_expires_at: int | None = Field(
        default=None,
        validation_alias="uploadUrlExpiresAt",
        serialization_alias="uploadUrlExpiresAt",
        description="Upload URL expiration timestamp in epoch milliseconds.",
    )

    @field_validator("image_urn")
    @classmethod
    def _check_image_urn(cls, value: str) -> str:
        """Validate that the returned image identifier is a LinkedIn image URN.

        Args:
            value (str): Candidate URN from ``value.image``.

        Returns:
            str: Validated image URN.
        """
        return _validate_image_urn(value)


class LinkedInPostCreateSchema(BaseSchema):
    """Input schema for ``POST /rest/posts``.

    Validates that ``author_urn`` is a person or organization URN, that
    ``article`` and ``media_urn`` are not supplied together (LinkedIn Posts
    API treats content variants as mutually exclusive), and that text-only
    posts carry non-empty ``commentary``.

    Attributes:
        author_urn (str): Author URN (``urn:li:person:...`` or
            ``urn:li:organization:...``).
        commentary (str): Post text body.
        visibility (LinkedInVisibilityEnum): Audience visibility.
        distribution (LinkedInFeedDistributionEnum): Feed distribution mode.
        lifecycle_state (LinkedInLifecycleStateEnum): Initial lifecycle state.
        article (LinkedInArticleContentSchema | None): Optional article link
            card. Mutually exclusive with ``media_urn``.
        media_urn (str | None): Optional uploaded image URN
            (``urn:li:image:...``). Mutually exclusive with ``article``.
        alt_text (str | None): Optional accessibility description for
            ``media_urn``.
    """

    author_urn: str = Field(
        ...,
        description="Author URN (urn:li:person:... or urn:li:organization:...).",
    )
    commentary: str = Field(
        ...,
        description="Post text commentary.",
    )
    visibility: LinkedInVisibilityEnum = Field(
        default=LinkedInVisibilityEnum.PUBLIC,
        description="Audience visibility of the post.",
    )
    distribution: LinkedInFeedDistributionEnum = Field(
        default=LinkedInFeedDistributionEnum.MAIN_FEED,
        description="Feed distribution mode.",
    )
    lifecycle_state: LinkedInLifecycleStateEnum = Field(
        default=LinkedInLifecycleStateEnum.PUBLISHED,
        description="Lifecycle state (PUBLISHED or DRAFT).",
    )
    article: LinkedInArticleContentSchema | None = Field(
        default=None,
        description="Optional link preview card; mutually exclusive with media_urn.",
    )
    media_urn: str | None = Field(
        default=None,
        description="Optional uploaded image URN; mutually exclusive with article.",
    )
    alt_text: str | None = Field(
        default=None,
        description="Optional alt text attached to media_urn.",
    )

    @field_validator("author_urn")
    @classmethod
    def _check_author_urn(cls, value: str) -> str:
        """Validate ``author_urn`` format.

        Args:
            value (str): Candidate author URN.

        Returns:
            str: Validated URN.
        """
        return _validate_author_urn(value)

    @field_validator("media_urn")
    @classmethod
    def _check_media_urn(cls, value: str | None) -> str | None:
        """Validate ``media_urn`` when provided.

        Args:
            value (str | None): Candidate image URN.

        Returns:
            str | None: Validated URN or ``None``.
        """
        if value is None:
            return None
        return _validate_image_urn(value)

    @model_validator(mode="after")
    def _check_content_exclusivity(self) -> LinkedInPostCreateSchema:
        """Enforce Posts API mutual exclusivity and non-empty text posts.

        Returns:
            LinkedInPostCreateSchema: The validated instance.

        Raises:
            ValueError: When both ``article`` and ``media_urn`` are given,
                when ``alt_text`` is given without ``media_urn``, or when
                ``commentary`` is empty on a text-only post.
        """
        if self.article is not None and self.media_urn is not None:
            raise ValueError(
                "article and media_urn are mutually exclusive in LinkedIn Posts API"
            )
        if self.alt_text is not None and self.media_urn is None:
            raise ValueError("alt_text requires media_urn to be set")
        if not self.commentary and self.article is None and self.media_urn is None:
            raise ValueError(
                "commentary must be non-empty when neither article nor media_urn is set"
            )
        return self

    def to_linkedin_payload(self) -> dict[str, JsonValue]:
        """Serialize into the JSON body expected by ``POST /rest/posts``.

        Returns:
            dict[str, JsonValue]: Request body matching LinkedIn's versioned
            Posts API schema.
        """
        payload: dict[str, JsonValue] = {
            "author": self.author_urn,
            "commentary": self.commentary,
            "visibility": str(self.visibility),
            "distribution": {
                "feedDistribution": str(self.distribution),
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": str(self.lifecycle_state),
            "isReshareDisabledByAuthor": False,
        }
        if self.article is not None:
            payload["content"] = {"article": self.article.to_linkedin_payload()}
        elif self.media_urn is not None:
            media: dict[str, JsonValue] = {"id": self.media_urn}
            if self.alt_text is not None:
                media["altText"] = self.alt_text
            payload["content"] = {"media": media}
        return payload


class LinkedInPostResultSchema(BaseSchema):
    """Result returned after creating a post via ``POST /rest/posts``.

    LinkedIn returns ``201 Created`` with an empty body and places the new
    post URN in the ``x-restli-id`` response header.

    Attributes:
        post_urn (str): Created post URN read from ``x-restli-id``.
        author_urn (str): Author URN the post was created under.
        visibility (LinkedInVisibilityEnum): Requested visibility.
        lifecycle_state (LinkedInLifecycleStateEnum): Requested lifecycle
            state.
    """

    post_urn: str = Field(..., min_length=1, description="Created LinkedIn post URN.")
    author_urn: str = Field(..., min_length=1, description="Author URN.")
    visibility: LinkedInVisibilityEnum = Field(..., description="Post visibility.")
    lifecycle_state: LinkedInLifecycleStateEnum = Field(
        ...,
        description="Post lifecycle state.",
    )


class LinkedInTokenSchema(BaseSchema):
    """OAuth 2.0 token response from ``POST /oauth/v2/accessToken``.

    Attributes:
        access_token (str): Bearer token for LinkedIn API calls.
        expires_in (int): Token lifetime in seconds.
        token_type (str): Token type, typically ``"Bearer"``.
        refresh_token (str | None): Optional refresh token when granted by
            LinkedIn's partner program.
        refresh_token_expires_in (int | None): Optional refresh token
            lifetime in seconds.
        scope (str | None): Space-separated scopes actually granted.
    """

    access_token: str = Field(..., min_length=1, description="OAuth 2.0 access token.")
    expires_in: int = Field(..., ge=0, description="Access token lifetime in seconds.")
    token_type: str = Field(default="Bearer", description="OAuth token type.")
    refresh_token: str | None = Field(
        default=None,
        description="Optional refresh token when granted.",
    )
    refresh_token_expires_in: int | None = Field(
        default=None,
        ge=0,
        description="Refresh token lifetime in seconds, when present.",
    )
    scope: str | None = Field(
        default=None,
        description="Space-separated scopes granted by LinkedIn.",
    )


class LinkedInUserInfoSchema(BaseSchema):
    """OpenID Connect profile returned by ``GET /v2/userinfo``.

    Attributes:
        sub (str): Stable LinkedIn member identifier.
        name (str | None): Full display name, when granted.
        given_name (str | None): First name, when granted.
        family_name (str | None): Last name, when granted.
        email (str | None): Primary e-mail address (requires ``email`` scope).
        email_verified (bool | None): Whether LinkedIn verified ``email``.
        picture (str | None): Profile picture URL, when available.
        locale (str | dict[str, str] | None): Locale string or
            ``{"country": ..., "language": ...}`` object returned by LinkedIn.
    """

    sub: str = Field(..., min_length=1, description="LinkedIn OpenID subject id.")
    name: str | None = Field(default=None, description="Full display name.")
    given_name: str | None = Field(default=None, description="Given name.")
    family_name: str | None = Field(default=None, description="Family name.")
    email: str | None = Field(default=None, description="E-mail address.")
    email_verified: bool | None = Field(
        default=None,
        description="Whether LinkedIn verified the e-mail address.",
    )
    picture: str | None = Field(default=None, description="Profile image URL.")
    locale: str | dict[str, str] | None = Field(
        default=None,
        description="Locale returned by LinkedIn userinfo.",
    )

    @property
    def person_urn(self) -> str:
        """Build the ``urn:li:person:<sub>`` author URN for personal posts.

        Returns:
            str: Author URN ready for :meth:`LinkedInClient.publish_post`.
        """
        return f"urn:li:person:{self.sub}"


__all__: list[str] = [
    "LinkedInArticleContentSchema",
    "LinkedInFeedDistributionEnum",
    "LinkedInLifecycleStateEnum",
    "LinkedInMediaUploadSchema",
    "LinkedInPostCreateSchema",
    "LinkedInPostResultSchema",
    "LinkedInTokenSchema",
    "LinkedInUserInfoSchema",
    "LinkedInVisibilityEnum",
]
