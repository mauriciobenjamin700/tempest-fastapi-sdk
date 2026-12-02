"""Stand-in for the LinkedIn Posts and Images API client.

:class:`FakeLinkedInClient` records every published post, uploaded image
and deleted post URN in memory so publishing workflows can be tested
offline without a LinkedIn app, OAuth token or network call. It validates
URNs and mutually exclusive content arguments using the same schemas as
:class:`~tempest_fastapi_sdk.integrations.social.linkedin.LinkedInClient`
and supports :meth:`fail_next` to exercise ``401``/``403``/``429`` error
branches.
"""

from __future__ import annotations

from dataclasses import dataclass

from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
    LinkedInArticleContentSchema,
    LinkedInFeedDistributionEnum,
    LinkedInLifecycleStateEnum,
    LinkedInPostCreateSchema,
    LinkedInPostResultSchema,
    LinkedInVisibilityEnum,
    _validate_author_urn,
    _validate_post_urn,
)
from tempest_fastapi_sdk.testing.fakes._control import _Steerable


@dataclass(frozen=True, slots=True)
class PublishedLinkedInPost:
    """One post recorded by :class:`FakeLinkedInClient`.

    Attributes:
        post_urn (str): Synthetic post URN assigned by the fake.
        payload (LinkedInPostCreateSchema): Validated input parameters.
    """

    post_urn: str
    payload: LinkedInPostCreateSchema


@dataclass(frozen=True, slots=True)
class UploadedLinkedInImage:
    """One image upload recorded by :class:`FakeLinkedInClient`.

    Attributes:
        image_urn (str): Synthetic ``urn:li:image:...`` URN assigned by the fake.
        owner_urn (str): Validated owner URN passed to ``upload_image``.
        data (bytes): Raw binary image bytes uploaded.
        content_type (str): MIME type sent for the binary upload.
    """

    image_urn: str
    owner_urn: str
    data: bytes
    content_type: str


class FakeLinkedInClient(_Steerable):
    """In-memory stand-in for ``LinkedInClient``.

    Example:
        >>> fake = FakeLinkedInClient()
        >>> image_urn = await fake.upload_image(
        ...     "urn:li:person:abc123",
        ...     b"\\xff\\xd8\\xff",
        ... )
        >>> result = await fake.publish_post(
        ...     "urn:li:person:abc123",
        ...     "Hello LinkedIn!",
        ...     media_urn=image_urn,
        ... )
        >>> len(fake.published_posts)
        1

    Attributes:
        calls (list[str]): Names of methods that ran, in order.
        published_posts (list[PublishedLinkedInPost]): Posts published, in order.
        uploaded_images (list[UploadedLinkedInImage]): Images uploaded, in order.
        deleted_posts (list[str]): Post URNs passed to ``delete_post``, in order.
    """

    def __init__(self) -> None:
        """Start with empty records and zero counters."""
        super().__init__()
        self._post_seq: int = 0
        self._image_seq: int = 0
        self.published_posts: list[PublishedLinkedInPost] = []
        self.uploaded_images: list[UploadedLinkedInImage] = []
        self.deleted_posts: list[str] = []

    async def __aenter__(self) -> FakeLinkedInClient:
        """Enter async context and return ``self``.

        Returns:
            FakeLinkedInClient: This fake client instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the fake client on context exit."""
        await self.aclose()

    async def aclose(self) -> None:
        """No-op close matching :meth:`LinkedInClient.aclose`."""
        self._record("aclose")

    async def publish_post(
        self,
        author_urn: str,
        commentary: str,
        *,
        visibility: LinkedInVisibilityEnum = LinkedInVisibilityEnum.PUBLIC,
        distribution: LinkedInFeedDistributionEnum = (
            LinkedInFeedDistributionEnum.MAIN_FEED
        ),
        lifecycle_state: LinkedInLifecycleStateEnum = (
            LinkedInLifecycleStateEnum.PUBLISHED
        ),
        article: LinkedInArticleContentSchema | None = None,
        media_urn: str | None = None,
        alt_text: str | None = None,
    ) -> LinkedInPostResultSchema:
        """Record a post instead of calling LinkedIn.

        Validates inputs through :class:`LinkedInPostCreateSchema` so invalid
        URNs or mutually exclusive content fail the same way as the real
        client.

        Args:
            author_urn (str): Author URN (``urn:li:person:...`` or
                ``urn:li:organization:...``).
            commentary (str): Post text body.
            visibility (LinkedInVisibilityEnum): Audience visibility.
            distribution (LinkedInFeedDistributionEnum): Feed distribution.
            lifecycle_state (LinkedInLifecycleStateEnum): Lifecycle state.
            article (LinkedInArticleContentSchema | None): Optional article card.
            media_urn (str | None): Optional image URN.
            alt_text (str | None): Optional alt text for ``media_urn``.

        Returns:
            LinkedInPostResultSchema: Synthetic post result with
            ``urn:li:share:fake-<n>``.

        Raises:
            ValueError: When inputs fail :class:`LinkedInPostCreateSchema`.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("publish_post")
        payload = LinkedInPostCreateSchema(
            author_urn=author_urn,
            commentary=commentary,
            visibility=visibility,
            distribution=distribution,
            lifecycle_state=lifecycle_state,
            article=article,
            media_urn=media_urn,
            alt_text=alt_text,
        )
        self._post_seq += 1
        post_urn: str = f"urn:li:share:fake-{self._post_seq}"
        self.published_posts.append(
            PublishedLinkedInPost(post_urn=post_urn, payload=payload)
        )
        return LinkedInPostResultSchema(
            post_urn=post_urn,
            author_urn=payload.author_urn,
            visibility=payload.visibility,
            lifecycle_state=payload.lifecycle_state,
        )

    async def upload_image(
        self,
        owner_urn: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
    ) -> str:
        """Record an image upload and return a synthetic ``urn:li:image:...`` URN.

        Args:
            owner_urn (str): Owner URN (``urn:li:person:...`` or
                ``urn:li:organization:...``).
            data (bytes): Raw binary image bytes.
            content_type (str): MIME type for the upload.

        Returns:
            str: Synthetic ``urn:li:image:fake-<n>`` URN.

        Raises:
            ValueError: When ``owner_urn`` is malformed, ``data`` is empty,
                or ``content_type`` is blank.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("upload_image")
        normalized_owner: str = _validate_author_urn(owner_urn)
        if not data:
            raise ValueError("LinkedIn image upload data must be non-empty")
        normalized_content_type: str = content_type.strip()
        if not normalized_content_type:
            raise ValueError("LinkedIn image content_type must be non-empty")
        self._image_seq += 1
        image_urn: str = f"urn:li:image:fake-{self._image_seq}"
        self.uploaded_images.append(
            UploadedLinkedInImage(
                image_urn=image_urn,
                owner_urn=normalized_owner,
                data=data,
                content_type=normalized_content_type,
            )
        )
        return image_urn

    async def delete_post(self, post_urn: str) -> None:
        """Record a post deletion.

        Args:
            post_urn (str): Post URN to delete.

        Raises:
            ValueError: When ``post_urn`` is malformed.
            BaseException: Whatever :meth:`fail_next` queued.
        """
        self._record("delete_post")
        normalized_urn: str = _validate_post_urn(post_urn)
        self.deleted_posts.append(normalized_urn)


__all__: list[str] = [
    "FakeLinkedInClient",
    "PublishedLinkedInPost",
    "UploadedLinkedInImage",
]
