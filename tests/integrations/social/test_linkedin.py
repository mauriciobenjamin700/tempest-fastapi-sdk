"""Offline tests for LinkedIn OAuth, Posts API, Images API and FakeLinkedInClient."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from tempest_fastapi_sdk.exceptions import (
    IntegrationDisabledException,
    LinkedInApiException,
    LinkedInForbiddenException,
    LinkedInRateLimitException,
    LinkedInUnauthorizedException,
)
from tempest_fastapi_sdk.integrations.social.linkedin import (
    LINKEDIN_API_VERSION,
    LINKEDIN_ORGANIZATION_SCOPES,
    LINKEDIN_PERSONAL_SCOPES,
    LINKEDIN_RESTLI_PROTOCOL_VERSION,
    LinkedInArticleContentSchema,
    LinkedInClient,
    LinkedInFeedDistributionEnum,
    LinkedInLifecycleStateEnum,
    LinkedInOAuthClient,
    LinkedInVisibilityEnum,
    linkedin_http_client,
)
from tempest_fastapi_sdk.testing.fakes import FakeLinkedInClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy


def _no_retry() -> RetryPolicy:
    """Return a single-attempt retry policy so error tests run immediately."""
    return RetryPolicy(max_attempts=1)


class TestLinkedInHttpClientFactory:
    """Validation and required protocol headers on ``linkedin_http_client``."""

    @pytest.mark.asyncio
    async def test_attaches_required_linkedin_headers(self) -> None:
        """Every outbound request carries Bearer, LinkedIn-Version and Rest.li 2.0."""
        seen_headers: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen_headers.update(dict(request.headers))
            return httpx.Response(
                201,
                headers={"x-restli-id": "urn:li:share:1001"},
            )

        http = linkedin_http_client(
            "secret-access-token",
            api_version="202506",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        async with LinkedInClient(http) as client:
            await client.publish_post("urn:li:person:abc123", "Hello world")

        assert seen_headers["authorization"] == "Bearer secret-access-token"
        assert seen_headers["linkedin-version"] == "202506"
        assert (
            seen_headers["x-restli-protocol-version"]
            == LINKEDIN_RESTLI_PROTOCOL_VERSION
        )
        assert seen_headers["content-type"] == "application/json"

    @pytest.mark.parametrize("bad_token", ["", "   "])
    def test_rejects_empty_access_token(self, bad_token: str) -> None:
        """Empty or whitespace-only tokens fail immediately."""
        with pytest.raises(ValueError, match="access_token"):
            linkedin_http_client(bad_token)

    @pytest.mark.parametrize(
        "bad_version",
        ["", "2025", "2025-05", "202500", "202513", "2025ab"],
    )
    def test_rejects_invalid_api_version(self, bad_version: str) -> None:
        """``api_version`` must match ``YYYYMM`` with month ``01..12``."""
        with pytest.raises(ValueError, match="api_version"):
            linkedin_http_client("tok", api_version=bad_version)

    def test_rejects_empty_base_url_and_invalid_timeout(self) -> None:
        """Empty base URLs and non-positive or non-finite timeouts fail."""
        with pytest.raises(ValueError, match="base_url"):
            linkedin_http_client("tok", base_url="   ")
        with pytest.raises(ValueError, match="timeout"):
            linkedin_http_client("tok", timeout=0.0)
        with pytest.raises(ValueError, match="timeout"):
            linkedin_http_client("tok", timeout=float("nan"))


class TestLinkedInOAuthClient:
    """Authorization URL scope separation, code exchange and OIDC userinfo."""

    def test_authorization_url_defaults_strictly_to_personal_scopes(self) -> None:
        """Personal defaults never include organization scopes."""
        oauth = LinkedInOAuthClient(client_id="app-123", client_secret="sec-456")
        url = oauth.authorization_url(
            redirect_uri="https://app.example.com/auth/linkedin/callback",
            state="csrf-state-1",
        )

        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert parsed.scheme == "https"
        assert parsed.netloc == "www.linkedin.com"
        assert parsed.path == "/oauth/v2/authorization"
        assert query["response_type"] == ["code"]
        assert query["client_id"] == ["app-123"]
        assert query["redirect_uri"] == [
            "https://app.example.com/auth/linkedin/callback"
        ]
        assert query["state"] == ["csrf-state-1"]
        scopes = query["scope"][0].split(" ")
        assert tuple(scopes) == LINKEDIN_PERSONAL_SCOPES
        assert "w_organization_social" not in scopes
        assert "r_organization_social" not in scopes

    def test_authorization_url_supports_explicit_organization_scopes(self) -> None:
        """Organization scopes are requested only when passed explicitly."""
        oauth = LinkedInOAuthClient(client_id="app-123", client_secret="sec-456")
        url = oauth.authorization_url(
            redirect_uri="https://app.example.com/callback",
            state="csrf-state-2",
            scopes=LINKEDIN_ORGANIZATION_SCOPES,
        )

        query = parse_qs(urlparse(url).query)
        assert tuple(query["scope"][0].split(" ")) == LINKEDIN_ORGANIZATION_SCOPES

    def test_authorization_url_validates_inputs(self) -> None:
        """Empty redirect_uri, state, scopes or client_id raise ``ValueError``."""
        oauth = LinkedInOAuthClient(client_id="app-123", client_secret="sec-456")
        with pytest.raises(ValueError, match="redirect_uri"):
            oauth.authorization_url(redirect_uri="", state="s")
        with pytest.raises(ValueError, match="state"):
            oauth.authorization_url(redirect_uri="https://app.example.com/cb", state="")
        with pytest.raises(ValueError, match="scope"):
            oauth.authorization_url(
                redirect_uri="https://app.example.com/cb",
                state="s",
                scopes=(),
            )
        with pytest.raises(ValueError, match="empty"):
            oauth.authorization_url(
                redirect_uri="https://app.example.com/cb",
                state="s",
                scopes=("openid", " "),
            )

    @pytest.mark.asyncio
    async def test_exchange_code_posts_form_encoded_payload(self) -> None:
        """``exchange_code`` POSTs form fields and parses the token response."""
        captured_form: dict[str, list[str]] = {}
        captured_content_type: str = ""

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal captured_content_type
            captured_content_type = request.headers.get("content-type", "")
            captured_form.update(parse_qs(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json={
                    "access_token": "AQV-token-123",
                    "expires_in": 5184000,
                    "refresh_token": "AQV-refresh-456",
                    "refresh_token_expires_in": 31536000,
                    "scope": "openid profile w_member_social",
                    "token_type": "Bearer",
                },
            )

        async with LinkedInOAuthClient(
            client_id="app-123",
            client_secret="sec-456",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        ) as oauth:
            token = await oauth.exchange_code(
                "auth-code-xyz",
                redirect_uri="https://app.example.com/callback",
            )

        assert "application/x-www-form-urlencoded" in captured_content_type
        assert captured_form == {
            "grant_type": ["authorization_code"],
            "code": ["auth-code-xyz"],
            "redirect_uri": ["https://app.example.com/callback"],
            "client_id": ["app-123"],
            "client_secret": ["sec-456"],
        }
        assert token.access_token == "AQV-token-123"
        assert token.expires_in == 5184000
        assert token.refresh_token == "AQV-refresh-456"
        assert token.refresh_token_expires_in == 31536000
        assert token.scope == "openid profile w_member_social"
        assert token.token_type == "Bearer"

    @pytest.mark.asyncio
    async def test_get_userinfo_returns_person_urn(self) -> None:
        """``get_userinfo`` calls ``GET /v2/userinfo`` and computes ``person_urn``."""
        seen_url: str = ""
        seen_auth: str = ""

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal seen_url, seen_auth
            seen_url = str(request.url)
            seen_auth = request.headers.get("authorization", "")
            return httpx.Response(
                200,
                json={
                    "sub": "member-789",
                    "name": "Ada Lovelace",
                    "given_name": "Ada",
                    "family_name": "Lovelace",
                    "email": "ada@example.com",
                    "email_verified": True,
                    "locale": {"country": "BR", "language": "pt"},
                },
            )

        async with LinkedInOAuthClient(
            client_id="app-123",
            client_secret="sec-456",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        ) as oauth:
            info = await oauth.get_userinfo("AQV-token-123")

        assert seen_url == "https://api.linkedin.com/v2/userinfo"
        assert seen_auth == "Bearer AQV-token-123"
        assert info.sub == "member-789"
        assert info.person_urn == "urn:li:person:member-789"
        assert info.email_verified is True

    @pytest.mark.asyncio
    async def test_disabled_oauth_client_raises_integration_disabled(self) -> None:
        """When ``enabled=False``, all OAuth operations raise ``503``."""
        async with LinkedInOAuthClient(
            client_id="",
            client_secret="",
            enabled=False,
        ) as oauth:
            with pytest.raises(IntegrationDisabledException) as exc_info:
                oauth.authorization_url(
                    redirect_uri="https://app.example.com/cb",
                    state="s",
                )
            assert exc_info.value.integration == "linkedin"

            with pytest.raises(IntegrationDisabledException):
                await oauth.exchange_code(
                    "code", redirect_uri="https://app.example.com"
                )

            with pytest.raises(IntegrationDisabledException):
                await oauth.get_userinfo("tok")


class TestLinkedInClient:
    """Posts API publishing, two-step image upload, deletion and error mapping."""

    @pytest.mark.asyncio
    async def test_publish_personal_text_post_reads_restli_id(self) -> None:
        """Personal post sends expected Posts API payload and reads ``x-restli-id``."""
        captured_body: dict[str, object] = {}
        captured_path: str = ""

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal captured_path
            captured_path = request.url.path
            captured_body.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                201,
                headers={"x-restli-id": "urn:li:share:718293041"},
            )

        http = linkedin_http_client(
            "tok-1",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        async with LinkedInClient(http) as client:
            result = await client.publish_post(
                "urn:li:person:abc123",
                "Announcing our new release.",
            )

        assert captured_path == "/rest/posts"
        assert captured_body == {
            "author": "urn:li:person:abc123",
            "commentary": "Announcing our new release.",
            "visibility": "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        assert result.post_urn == "urn:li:share:718293041"
        assert result.author_urn == "urn:li:person:abc123"
        assert result.visibility == LinkedInVisibilityEnum.PUBLIC
        assert result.lifecycle_state == LinkedInLifecycleStateEnum.PUBLISHED

    @pytest.mark.asyncio
    async def test_publish_organization_post_with_article_card(self) -> None:
        """Organization post serializes ``content.article`` and non-default enums."""
        captured_body: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured_body.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                201,
                headers={"x-restli-id": "urn:li:ugcPost:998877"},
            )

        http = linkedin_http_client(
            "org-tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        article = LinkedInArticleContentSchema(
            source="https://example.com/blog/linkedin-sdk",
            title="Automating LinkedIn Posts",
            description="Built with tempest-fastapi-sdk.",
            thumbnail="urn:li:image:C4D22AQH1",
        )
        async with LinkedInClient(http) as client:
            result = await client.publish_post(
                "urn:li:organization:551234",
                "Read our engineering notes.",
                visibility=LinkedInVisibilityEnum.CONNECTIONS,
                distribution=LinkedInFeedDistributionEnum.NONE,
                lifecycle_state=LinkedInLifecycleStateEnum.DRAFT,
                article=article,
            )

        assert captured_body["author"] == "urn:li:organization:551234"
        assert captured_body["visibility"] == "CONNECTIONS"
        assert captured_body["lifecycleState"] == "DRAFT"
        assert captured_body["distribution"] == {
            "feedDistribution": "NONE",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        }
        assert captured_body["content"] == {
            "article": {
                "source": "https://example.com/blog/linkedin-sdk",
                "title": "Automating LinkedIn Posts",
                "description": "Built with tempest-fastapi-sdk.",
                "thumbnail": "urn:li:image:C4D22AQH1",
            }
        }
        assert result.post_urn == "urn:li:ugcPost:998877"

    @pytest.mark.asyncio
    async def test_upload_image_two_step_and_publish_media_post(self) -> None:
        """``upload_image`` initializes, PUTs raw bytes, and feeds ``publish_post``."""
        requests_seen: list[tuple[str, str, str, bytes]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests_seen.append(
                (
                    request.method,
                    str(request.url),
                    request.headers.get("content-type", ""),
                    request.content,
                )
            )
            if request.url.path == "/rest/images":
                assert request.url.params.get("action") == "initializeUpload"
                body = json.loads(request.content.decode("utf-8"))
                assert body == {
                    "initializeUploadRequest": {"owner": "urn:li:person:abc123"}
                }
                return httpx.Response(
                    200,
                    json={
                        "value": {
                            "uploadUrl": "https://www.linkedin.com/dms-uploads/upload-1",
                            "uploadUrlExpiresAt": 1760000000000,
                            "image": "urn:li:image:C4E22AQImage1",
                        }
                    },
                )
            if str(request.url) == "https://www.linkedin.com/dms-uploads/upload-1":
                return httpx.Response(201)
            if request.url.path == "/rest/posts":
                post_body = json.loads(request.content.decode("utf-8"))
                assert post_body["content"] == {
                    "media": {
                        "id": "urn:li:image:C4E22AQImage1",
                        "altText": "Architecture diagram",
                    }
                }
                return httpx.Response(
                    201,
                    headers={"x-restli-id": "urn:li:share:media-1"},
                )
            raise AssertionError(f"unexpected request: {request.method} {request.url}")

        http = linkedin_http_client(
            "tok-img",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        png_bytes = b"\x89PNG\r\n\x1a\nfake-image-payload"
        async with LinkedInClient(http) as client:
            image_urn = await client.upload_image(
                "urn:li:person:abc123",
                png_bytes,
                content_type="image/png",
            )
            result = await client.publish_post(
                "urn:li:person:abc123",
                "Fresh architecture diagram.",
                media_urn=image_urn,
                alt_text="Architecture diagram",
            )

        assert image_urn == "urn:li:image:C4E22AQImage1"
        assert result.post_urn == "urn:li:share:media-1"
        assert len(requests_seen) == 3
        assert requests_seen[0][0] == "POST"
        assert requests_seen[1] == (
            "PUT",
            "https://www.linkedin.com/dms-uploads/upload-1",
            "image/png",
            png_bytes,
        )
        assert requests_seen[2][0] == "POST"

    @pytest.mark.asyncio
    async def test_delete_post_percent_encodes_urn(self) -> None:
        """``delete_post`` encodes ``:`` as ``%3A`` in the Rest.li path."""
        captured_raw_path: bytes = b""
        captured_method: str = ""

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal captured_raw_path, captured_method
            captured_method = request.method
            captured_raw_path = request.url.raw_path
            return httpx.Response(204)

        http = linkedin_http_client(
            "tok-del",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        async with LinkedInClient(http) as client:
            await client.delete_post("urn:li:share:718293041")

        assert captured_method == "DELETE"
        assert captured_raw_path == b"/rest/posts/urn%3Ali%3Ashare%3A718293041"

    @pytest.mark.asyncio
    async def test_publish_post_rejects_invalid_urn_and_conflicting_content(
        self,
    ) -> None:
        """Invalid URNs, both article+media, alt_text alone, and empty text fail."""
        http = linkedin_http_client(
            "tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(lambda _: httpx.Response(201)),
        )
        article = LinkedInArticleContentSchema(
            source="https://example.com",
            title="Example",
        )
        async with LinkedInClient(http) as client:
            with pytest.raises(ValueError, match="author URN"):
                await client.publish_post("not-a-urn", "Hello")

            with pytest.raises(ValueError, match="mutually exclusive"):
                await client.publish_post(
                    "urn:li:person:abc",
                    "Both",
                    article=article,
                    media_urn="urn:li:image:123",
                )

            with pytest.raises(ValueError, match="alt_text"):
                await client.publish_post(
                    "urn:li:person:abc",
                    "No media",
                    alt_text="dangling alt text",
                )

            with pytest.raises(ValueError, match="commentary"):
                await client.publish_post("urn:li:person:abc", "   ")

            with pytest.raises(ValueError, match="post URN"):
                await client.delete_post("urn:li:share:../other")

    @pytest.mark.asyncio
    async def test_publish_post_requires_restli_id_header(self) -> None:
        """A ``201`` missing ``x-restli-id`` raises ``LinkedInApiException``."""
        http = linkedin_http_client(
            "tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(lambda _: httpx.Response(201)),
        )
        async with LinkedInClient(http) as client:
            with pytest.raises(LinkedInApiException) as exc_info:
                await client.publish_post("urn:li:person:abc", "Hello")

        assert exc_info.value.reason == "missing_post_id"
        assert exc_info.value.upstream_status == 201

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "body", "headers", "expected_cls", "expected_code"),
        [
            (
                401,
                {"code": "REVOKED_ACCESS_TOKEN", "serviceErrorCode": 65601},
                {},
                LinkedInUnauthorizedException,
                "LINKEDIN_UNAUTHORIZED",
            ),
            (
                403,
                {
                    "code": "ACCESS_DENIED",
                    "serviceErrorCode": 100,
                    "message": "Not enough permissions to access: posts.CREATE",
                },
                {},
                LinkedInForbiddenException,
                "LINKEDIN_FORBIDDEN",
            ),
            (
                429,
                {"code": "TOO_MANY_REQUESTS", "message": "Rate limit exceeded"},
                {"Retry-After": "45"},
                LinkedInRateLimitException,
                "LINKEDIN_RATE_LIMITED",
            ),
            (
                500,
                {"message": "Internal error"},
                {},
                LinkedInApiException,
                "LINKEDIN_API_ERROR",
            ),
        ],
    )
    async def test_error_status_classification(
        self,
        status: int,
        body: dict[str, object],
        headers: dict[str, str],
        expected_cls: type[LinkedInApiException],
        expected_code: str,
    ) -> None:
        """401, 403, 429 and 5xx map to typed ``LinkedInApiException`` subclasses."""
        http = linkedin_http_client(
            "tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(
                lambda _: httpx.Response(status, json=body, headers=headers)
            ),
        )
        async with LinkedInClient(http) as client:
            with pytest.raises(expected_cls) as exc_info:
                await client.publish_post("urn:li:person:abc", "Hello")

        exc = exc_info.value
        assert isinstance(exc, LinkedInApiException)
        assert exc.code == expected_code
        assert exc.upstream_status == status
        if status == 429:
            assert exc.retry_after == 45.0
            assert exc.status_code == 503
        else:
            assert exc.status_code == 502
        if "serviceErrorCode" in body:
            assert exc.service_error_code == body["serviceErrorCode"]

    @pytest.mark.asyncio
    async def test_network_error_maps_to_linkedin_api_exception(self) -> None:
        """Transport errors become ``LinkedInApiException(upstream_status=None)``."""

        def fail_connect(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        http = linkedin_http_client(
            "tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(fail_connect),
        )
        async with LinkedInClient(http) as client:
            with pytest.raises(LinkedInApiException) as exc_info:
                await client.publish_post("urn:li:person:abc", "Hello")

        assert exc_info.value.upstream_status is None
        assert exc_info.value.reason == "network_error"

    @pytest.mark.asyncio
    async def test_disabled_client_raises_integration_disabled(self) -> None:
        """``enabled=False`` stops calls before touching HTTP."""
        called: bool = False

        def handler(_: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:1"})

        http = linkedin_http_client(
            "tok",
            retry_policy=_no_retry(),
            transport=httpx.MockTransport(handler),
        )
        async with LinkedInClient(http, enabled=False) as client:
            with pytest.raises(IntegrationDisabledException) as exc_info:
                await client.publish_post("urn:li:person:abc", "Hello")

        assert exc_info.value.integration == "linkedin"
        assert called is False


class TestFakeLinkedInClient:
    """In-memory fake records calls, validates inputs and supports ``fail_next``."""

    @pytest.mark.asyncio
    async def test_records_upload_publish_delete_and_supports_fail_next(self) -> None:
        """Fake tracks full lifecycle and raises queued errors on demand."""
        async with FakeLinkedInClient() as fake:
            image_urn = await fake.upload_image(
                "urn:li:organization:42",
                b"jpeg-bytes",
                content_type="image/jpeg",
            )
            result = await fake.publish_post(
                "urn:li:organization:42",
                "Company update",
                media_urn=image_urn,
                alt_text="Banner",
            )
            await fake.delete_post(result.post_urn)

            fake.fail_next(LinkedInRateLimitException(retry_after=60.0))
            with pytest.raises(LinkedInRateLimitException) as exc_info:
                await fake.publish_post("urn:li:organization:42", "Throttled")
            assert exc_info.value.retry_after == 60.0

        assert len(fake.uploaded_images) == 1
        assert fake.uploaded_images[0].image_urn == image_urn
        assert fake.uploaded_images[0].data == b"jpeg-bytes"
        assert len(fake.published_posts) == 1
        assert fake.published_posts[0].post_urn == result.post_urn
        assert fake.published_posts[0].payload.media_urn == image_urn
        assert fake.deleted_posts == [result.post_urn]
        assert fake.calls == [
            "upload_image",
            "publish_post",
            "delete_post",
            "publish_post",
            "aclose",
        ]

    @pytest.mark.asyncio
    async def test_fake_enforces_same_validation_as_real_client(self) -> None:
        """Invalid URNs or empty image bytes fail on the fake too."""
        fake = FakeLinkedInClient()
        with pytest.raises(ValueError, match="author URN"):
            await fake.publish_post("bad-urn", "Hello")
        with pytest.raises(ValueError, match="non-empty"):
            await fake.upload_image("urn:li:person:1", b"")
        with pytest.raises(ValueError, match="post URN"):
            await fake.delete_post("not-a-post")
        assert LINKEDIN_API_VERSION == "202505"
