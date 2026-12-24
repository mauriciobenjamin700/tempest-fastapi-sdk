"""Async client for LinkedIn's versioned Posts API and Images API.

Implements the publishing workflow described in LinkedIn's Marketing /
Community Management documentation:

* ``POST /rest/posts`` — creates a personal (``urn:li:person:...``) or
  organization (``urn:li:organization:...``) post and reads the created
  post URN from the ``x-restli-id`` header on ``201``.
* ``POST /rest/images?action=initializeUpload`` followed by a binary ``PUT``
  to the returned ``uploadUrl`` — uploads an image and returns its
  ``urn:li:image:...`` URN ready for :meth:`LinkedInClient.publish_post`.
* ``DELETE /rest/posts/{encoded_urn}`` — removes an existing post with the
  URN percent-encoded (escaping ``:`` as ``%3A``).
"""

from __future__ import annotations

from collections.abc import Mapping
from urllib.parse import quote

import httpx
from pydantic import ValidationError

from tempest_fastapi_sdk.integrations.social.linkedin._errors import (
    raise_for_linkedin_response,
)
from tempest_fastapi_sdk.integrations.social.linkedin.environment import (
    LINKEDIN_RESTLI_ID_HEADER,
)
from tempest_fastapi_sdk.integrations.social.linkedin.schemas import (
    LinkedInArticleContentSchema,
    LinkedInFeedDistributionEnum,
    LinkedInLifecycleStateEnum,
    LinkedInMediaUploadSchema,
    LinkedInPostCreateSchema,
    LinkedInPostResultSchema,
    LinkedInVisibilityEnum,
    _validate_author_urn,
    _validate_post_urn,
)
from tempest_fastapi_sdk.utils.http_client import CircuitOpenError, HTTPClient


class LinkedInClient:
    """Async client for publishing posts and images to LinkedIn.

    Wrap an :class:`~tempest_fastapi_sdk.utils.HTTPClient` created by
    :func:`~tempest_fastapi_sdk.integrations.social.linkedin.linkedin_http_client`
    so every request carries ``Authorization: Bearer``, ``LinkedIn-Version``
    and ``X-Restli-Protocol-Version: 2.0.0``.

    Example:
        >>> http = linkedin_http_client("access-token")
        >>> async with LinkedInClient(http) as client:
        ...     result = await client.publish_post(
        ...         "urn:li:person:abc123",
        ...         "Shipping LinkedIn publishing support.",
        ...     )
        ...     result.post_urn
    """

    def __init__(self, http: HTTPClient, *, enabled: bool = True) -> None:
        """Initialize the LinkedIn Posts client.

        Args:
            http (HTTPClient): Pre-configured client from
                :func:`linkedin_http_client`.
            enabled (bool): Kill-switch mirror of ``LINKEDIN_ENABLED``. When
                ``False``, every operation raises
                :class:`~tempest_fastapi_sdk.exceptions.IntegrationDisabledException`.
        """
        self._http: HTTPClient = http
        self._enabled: bool = enabled

    async def __aenter__(self) -> LinkedInClient:
        """Enter async context and return ``self``.

        Returns:
            LinkedInClient: This client instance.
        """
        return self

    async def __aexit__(self, *_: object) -> None:
        """Close the wrapped HTTP client on context exit."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the wrapped :class:`HTTPClient`. Safe to call twice."""
        await self._http.aclose()

    def _ensure_enabled(self) -> None:
        """Refuse calls when the integration kill-switch is turned off.

        Raises:
            IntegrationDisabledException: Always raised when ``enabled`` is
                ``False``.
        """
        if not self._enabled:
            from tempest_fastapi_sdk.exceptions.integration import (
                IntegrationDisabledException,
            )

            raise IntegrationDisabledException("linkedin")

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
        """Create a post on LinkedIn via ``POST /rest/posts``.

        Supports text-only posts, external article cards (``article``), and
        single-image posts (``media_urn`` returned by :meth:`upload_image`).
        ``article`` and ``media_urn`` are mutually exclusive.

        Args:
            author_urn (str): Author URN (``urn:li:person:<id>`` for personal
                posts or ``urn:li:organization:<id>`` for company pages).
            commentary (str): Post text body.
            visibility (LinkedInVisibilityEnum): Audience visibility.
                Defaults to :attr:`LinkedInVisibilityEnum.PUBLIC`.
            distribution (LinkedInFeedDistributionEnum): Feed distribution
                mode. Defaults to :attr:`LinkedInFeedDistributionEnum.MAIN_FEED`.
            lifecycle_state (LinkedInLifecycleStateEnum): Initial lifecycle
                state. Defaults to :attr:`LinkedInLifecycleStateEnum.PUBLISHED`.
            article (LinkedInArticleContentSchema | None): Optional external
                article card. Cannot be combined with ``media_urn``.
            media_urn (str | None): Optional ``urn:li:image:...`` from
                :meth:`upload_image`. Cannot be combined with ``article``.
            alt_text (str | None): Optional alt text for ``media_urn``.

        Returns:
            LinkedInPostResultSchema: Created post metadata carrying the
            ``post_urn`` read from the ``x-restli-id`` response header.

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``author_urn`` or ``media_urn`` is malformed,
                both ``article`` and ``media_urn`` are given, ``alt_text`` is
                given without ``media_urn``, or a text-only post has empty
                ``commentary``.
            LinkedInUnauthorizedException: When LinkedIn answers ``401``.
            LinkedInForbiddenException: When LinkedIn answers ``403``.
            LinkedInRateLimitException: When LinkedIn answers ``429``.
            LinkedInApiException: On any other non-2xx response, missing
                ``x-restli-id`` header, or network failure.
        """
        self._ensure_enabled()
        post = LinkedInPostCreateSchema(
            author_urn=author_urn,
            commentary=commentary,
            visibility=visibility,
            distribution=distribution,
            lifecycle_state=lifecycle_state,
            article=article,
            media_urn=media_urn,
            alt_text=alt_text,
        )

        try:
            response = await self._http.post(
                "/rest/posts",
                json=post.to_linkedin_payload(),
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not reach LinkedIn Posts API",
            ) from exc

        if response.is_error:
            raise_for_linkedin_response(response)

        post_urn: str = response.headers.get(LINKEDIN_RESTLI_ID_HEADER, "").strip()
        if not post_urn:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=response.status_code,
                reason="missing_post_id",
                message="LinkedIn created the post without an x-restli-id header",
            )
        return LinkedInPostResultSchema(
            post_urn=post_urn,
            author_urn=post.author_urn,
            visibility=post.visibility,
            lifecycle_state=post.lifecycle_state,
        )

    async def upload_image(
        self,
        owner_urn: str,
        data: bytes,
        *,
        content_type: str = "image/jpeg",
    ) -> str:
        """Upload an image using LinkedIn's two-step Images API flow.

        Step 1 initializes the upload via
        ``POST /rest/images?action=initializeUpload`` with ``owner_urn``.
        Step 2 sends the raw image bytes via ``PUT`` to the returned
        ``uploadUrl`` with ``Content-Type: <content_type>``.

        Args:
            owner_urn (str): Asset owner URN (``urn:li:person:<id>`` or
                ``urn:li:organization:<id>``). Must match the ``author_urn``
                used in :meth:`publish_post`.
            data (bytes): Raw binary image bytes.
            content_type (str): MIME type sent on the binary ``PUT`` step.
                Defaults to ``"image/jpeg"``.

        Returns:
            str: Uploaded ``urn:li:image:...`` URN ready for
            ``publish_post(..., media_urn=...)``.

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``owner_urn`` is malformed, ``data`` is empty,
                or ``content_type`` is blank.
            LinkedInUnauthorizedException: When LinkedIn answers ``401``.
            LinkedInForbiddenException: When LinkedIn answers ``403``.
            LinkedInRateLimitException: When LinkedIn answers ``429``.
            LinkedInApiException: On any other upstream error, malformed
                initialization payload, or network failure.
        """
        self._ensure_enabled()
        normalized_owner: str = _validate_author_urn(owner_urn)
        if not data:
            raise ValueError("LinkedIn image upload data must be non-empty")
        normalized_content_type: str = content_type.strip()
        if not normalized_content_type:
            raise ValueError("LinkedIn image content_type must be non-empty")

        try:
            init_response = await self._http.post(
                "/rest/images",
                params={"action": "initializeUpload"},
                json={"initializeUploadRequest": {"owner": normalized_owner}},
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not reach LinkedIn Images API",
            ) from exc

        if init_response.is_error:
            raise_for_linkedin_response(init_response)

        try:
            init_body: object = init_response.json()
        except ValueError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=init_response.status_code,
                reason="invalid_response",
                message="LinkedIn initializeUpload returned invalid JSON",
            ) from exc

        value_block: object = (
            init_body.get("value") if isinstance(init_body, Mapping) else None
        )
        if not isinstance(value_block, Mapping):
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=init_response.status_code,
                reason="invalid_response",
                message="LinkedIn initializeUpload payload missing 'value' object",
            )

        try:
            upload_info = LinkedInMediaUploadSchema.model_validate(value_block)
        except ValidationError as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=init_response.status_code,
                reason="invalid_response",
                message="LinkedIn initializeUpload payload missing uploadUrl or image",
            ) from exc

        try:
            put_response = await self._http.put(
                upload_info.upload_url,
                content=data,
                headers={"Content-Type": normalized_content_type},
            )
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not upload image binary to LinkedIn uploadUrl",
            ) from exc

        if put_response.is_error:
            raise_for_linkedin_response(put_response)

        return upload_info.image_urn

    async def delete_post(self, post_urn: str) -> None:
        """Delete a post via ``DELETE /rest/posts/{encoded_post_urn}``.

        Percent-encodes ``post_urn`` with ``safe=""`` so ``:`` becomes
        ``%3A`` as required by Rest.li 2.0 path keys.

        Args:
            post_urn (str): Post URN (for example ``urn:li:share:...`` or
                ``urn:li:ugcPost:...``).

        Raises:
            IntegrationDisabledException: When ``enabled`` is ``False``.
            ValueError: When ``post_urn`` is malformed or contains path
                traversal segments.
            LinkedInUnauthorizedException: When LinkedIn answers ``401``.
            LinkedInForbiddenException: When LinkedIn answers ``403``.
            LinkedInRateLimitException: When LinkedIn answers ``429``.
            LinkedInApiException: On any other non-2xx response or network
                failure.
        """
        self._ensure_enabled()
        normalized_urn: str = _validate_post_urn(post_urn)
        encoded_urn: str = quote(normalized_urn, safe="")

        try:
            response = await self._http.delete(f"/rest/posts/{encoded_urn}")
        except (httpx.HTTPError, CircuitOpenError) as exc:
            from tempest_fastapi_sdk.exceptions.integration import LinkedInApiException

            raise LinkedInApiException(
                upstream_status=None,
                reason="network_error",
                message="Could not reach LinkedIn Posts API",
            ) from exc

        if response.is_error:
            raise_for_linkedin_response(response)


__all__: list[str] = ["LinkedInClient"]
