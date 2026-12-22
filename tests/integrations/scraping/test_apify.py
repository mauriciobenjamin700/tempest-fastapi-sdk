"""Offline tests for the Apify REST API v2 client, Instagram helpers and fake."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import httpx
import pytest
from pydantic import JsonValue

from tempest_fastapi_sdk.exceptions import (
    ApifyRequestException,
    default_message_catalog,
)
from tempest_fastapi_sdk.integrations.scraping import (
    APIFY_BASE_URL,
    DEFAULT_INSTAGRAM_POST_ACTOR_ID,
    DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
    ApifyClient,
    ApifyClientProtocol,
    InstagramApifyScraper,
    InstagramPostSchema,
    InstagramProfileSchema,
    apify_http_client,
    extract_instagram_username,
    instagram_profile_url,
    normalize_actor_id,
)
from tempest_fastapi_sdk.testing import FakeApifyClient as TopFakeApifyClient
from tempest_fastapi_sdk.testing.fakes import ApifyActorCall, FakeApifyClient
from tempest_fastapi_sdk.utils.retry import RetryPolicy


class TestApifyHttpClientFactory:
    """Validate authentication headers, URL hygiene and input checks."""

    @pytest.mark.parametrize("bad_token", ["", "   ", "\t\n"])
    def test_rejects_empty_api_token(self, bad_token: str) -> None:
        with pytest.raises(ValueError, match="api_token"):
            apify_http_client(bad_token)

    @pytest.mark.parametrize("bad_url", ["", "   ", "/"])
    def test_rejects_empty_base_url(self, bad_url: str) -> None:
        with pytest.raises(ValueError, match="base_url"):
            apify_http_client("apify_api_secret", base_url=bad_url)

    @pytest.mark.parametrize("bad_timeout", [0.0, -5.0])
    def test_rejects_non_positive_timeout(self, bad_timeout: float) -> None:
        with pytest.raises(ValueError, match="timeout"):
            apify_http_client("apify_api_secret", timeout=bad_timeout)

    def test_defaults_and_trailing_slash_normalization(self) -> None:
        http = apify_http_client(
            "  apify_api_secret  ",
            base_url="https://api.apify.com/v2/",
            timeout=60.0,
        )

        assert http.base_url == APIFY_BASE_URL
        assert http.timeout == 60.0
        assert http.retry_policy.retry_on_read_timeout is False


class TestApifyClient:
    """Verify actor execution, header auth, traversal rejection and error mapping."""

    @pytest.mark.asyncio
    async def test_sends_bearer_header_and_never_puts_token_in_query(self) -> None:
        captured_requests: list[httpx.Request] = []
        secret = "apify_api_super_secret_token"

        def handler(request: httpx.Request) -> httpx.Response:
            captured_requests.append(request)
            return httpx.Response(200, json=[{"id": "1", "ok": True}])

        http = apify_http_client(
            secret,
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        )
        async with ApifyClient(http) as client:
            items = await client.run_actor_sync_items(
                "apify/instagram-scraper",
                {"directUrls": ["https://www.instagram.com/padaria/"]},
                timeout=30.0,
            )

        assert items == [{"id": "1", "ok": True}]
        assert len(captured_requests) == 1
        req = captured_requests[0]
        assert req.method == "POST"
        expected_path = "/v2/acts/apify~instagram-scraper/run-sync-get-dataset-items"
        assert req.url.path == expected_path
        assert req.headers["authorization"] == f"Bearer {secret}"
        assert req.headers["accept"] == "application/json"
        assert "token" not in req.url.params
        assert secret not in str(req.url)
        assert json.loads(req.content.decode("utf-8")) == {
            "directUrls": ["https://www.instagram.com/padaria/"]
        }

    @pytest.mark.parametrize(
        ("raw_actor_id", "expected"),
        [
            ("apify~instagram-scraper", "apify~instagram-scraper"),
            ("apify/instagram-scraper", "apify~instagram-scraper"),
            ("aYG0l9s7dbB7j3gbS", "aYG0l9s7dbB7j3gbS"),
            ("john.doe/my_actor-1", "john.doe~my_actor-1"),
        ],
    )
    def test_normalize_actor_id_accepts_valid_shapes(
        self, raw_actor_id: str, expected: str
    ) -> None:
        assert normalize_actor_id(raw_actor_id) == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_actor_id",
        [
            "",
            "   ",
            ".",
            "..",
            "../secret",
            "apify/../other",
            "/apify/instagram-scraper",
            "apify/instagram-scraper/",
            "~apify~instagram-scraper",
            "apify~instagram-scraper~",
            "a/b/c",
            "a~b~c",
            "a/b~c",
            "apify~scraper?token=leak",
            "apify~scraper#fragment",
            "apify~scraper%2f..",
            "apify scraper",
            "apify\\scraper",
        ],
    )
    async def test_rejects_traversal_and_invalid_actor_ids_without_http(
        self, bad_actor_id: str
    ) -> None:
        called = False

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json=[])

        http = apify_http_client(
            "apify_api_secret",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        )
        async with ApifyClient(http) as client:
            with pytest.raises(ValueError, match="actor_id"):
                await client.run_actor_sync_items(bad_actor_id, {})

        assert called is False

    @pytest.mark.asyncio
    async def test_rejects_non_positive_call_timeout(self) -> None:
        http = apify_http_client(
            "apify_api_secret",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[])),
        )
        async with ApifyClient(http) as client:
            with pytest.raises(ValueError, match="timeout"):
                await client.run_actor_sync_items(
                    "apify~instagram-scraper", {}, timeout=0.0
                )

    @pytest.mark.asyncio
    async def test_http_error_raises_apify_request_exception(self) -> None:
        secret = "apify_api_never_leak_me"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                401,
                json={
                    "error": {
                        "type": "user-or-token-not-found",
                        "message": "Authentication token is not valid",
                    }
                },
            )

        http = apify_http_client(
            secret,
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        )
        async with ApifyClient(http) as client:
            with pytest.raises(ApifyRequestException) as exc_info:
                await client.run_actor_sync_items("apify~instagram-scraper", {})

        exc = exc_info.value
        assert exc.status_code == 502
        assert exc.code == "APIFY_REQUEST_FAILED"
        assert exc.upstream_status == 401
        assert exc.actor_id == "apify~instagram-scraper"
        assert exc.upstream_detail == (
            "user-or-token-not-found: Authentication token is not valid"
        )
        assert exc.details["detail"] == (
            "user-or-token-not-found: Authentication token is not valid"
        )
        assert exc.details["status"] == 401
        assert secret not in str(exc)

    @pytest.mark.asyncio
    async def test_transport_error_raises_apify_request_exception(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        http = apify_http_client(
            "apify_api_secret",
            retry_policy=RetryPolicy(max_attempts=1, retry_on_read_timeout=False),
            transport=httpx.MockTransport(handler),
        )
        async with ApifyClient(http) as client:
            with pytest.raises(ApifyRequestException) as exc_info:
                await client.run_actor_sync_items("apify~instagram-scraper", {})

        exc = exc_info.value
        assert exc.upstream_status is None
        assert exc.upstream_detail == "ReadTimeout"
        assert exc.details["detail"] == "ReadTimeout"
        assert isinstance(exc.__cause__, httpx.ReadTimeout)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("response", "expected_detail"),
        [
            (httpx.Response(200, content=b"not-json"), "invalid_json"),
            (httpx.Response(200, json={"not": "a list"}), "invalid_items_payload"),
            (httpx.Response(200, json=["not-a-dict"]), "invalid_items_payload"),
        ],
    )
    async def test_invalid_payload_raises_apify_request_exception(
        self, response: httpx.Response, expected_detail: str
    ) -> None:
        http = apify_http_client(
            "apify_api_secret",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(lambda _: response),
        )
        async with ApifyClient(http) as client:
            with pytest.raises(ApifyRequestException) as exc_info:
                await client.run_actor_sync_items("apify~instagram-scraper", {})

        assert exc_info.value.upstream_detail == expected_detail
        assert exc_info.value.details["detail"] == expected_detail
        assert exc_info.value.upstream_status == 200

    def test_exception_has_pt_br_and_en_us_translations(self) -> None:
        catalog = default_message_catalog()
        exc = ApifyRequestException(upstream_status=500, actor_id="apify~test")

        assert catalog.resolve(exc.code, "pt-BR") == "O Apify recusou a requisição"
        assert catalog.resolve(exc.code, "en-US") == "Apify refused the request"


class TestInstagramPureHelpers:
    """Test username extraction and canonical profile URL generation."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("https://www.instagram.com/RestauranteBoaMesa/", "restauranteboamesa"),
            (
                "http://instagram.com/cafe.sp?utm_source=ig_web_copy_link&igsh=123",
                "cafe.sp",
            ),
            ("https://m.instagram.com/loja_123/#bio", "loja_123"),
            ("https://instagr.am/Padaria.Central", "padaria.central"),
            ("instagram.com/padaria_sp/", "padaria_sp"),
            ("www.instagram.com/@Padaria_SP", "padaria_sp"),
            ("https://www.instagram.com/cafe.sp/reels/", "cafe.sp"),
            ("@Cafe.Central", "cafe.central"),
            ("  cafe_central  ", "cafe_central"),
            ("_underscore_", "_underscore_"),
            ("a", "a"),
            ("a" * 30, "a" * 30),
            (
                "Siga no insta https://www.instagram.com/bistro.sul/!",
                "bistro.sul",
            ),
        ],
    )
    def test_extract_instagram_username_valid_inputs(
        self, raw: str, expected: str
    ) -> None:
        assert extract_instagram_username(raw) == expected

    @pytest.mark.parametrize(
        "raw",
        [
            "",
            "   ",
            "https://instagram.com/",
            "https://instagram.com/p/CxYz123/",
            "https://instagram.com/reel/CxYz123/",
            "https://instagram.com/reels/CxYz123/",
            "https://instagram.com/stories/user123/999/",
            "https://instagram.com/explore/tags/coffee/",
            "https://instagram.com/accounts/login/",
            "https://instagram.com/direct/inbox/",
            "https://instagram.com/tv/ABC/",
            "https://instagram.com/about/",
            "https://instagram.com/legal/privacy/",
            "https://instagram.com/developer/",
            "https://instagram.com/privacy/",
            "https://instagram.com/terms/",
            "https://instagram.com/directory/",
            "https://instagram.com/lite/",
            "https://instagram.com/nametag/",
            "https://instagram.com/session/",
            "https://instagram.com/challenge/",
            "https://instagram.com/oauth/",
            "https://instagram.com/api/",
            "https://instagram.com/graphql/",
            "https://instagram.com/static/",
            "@p",
            "explore",
            "stories",
            "https://facebook.com/padaria",
            "https://evilinstagram.com/padaria",
            "user@example.com",
            "hello world",
            "my-shop",
            ".leadingdot",
            "trailingdot.",
            "double..dot",
            "inválido",
            "a" * 31,
            "foo/bar",
        ],
    )
    def test_extract_instagram_username_rejects_invalid_and_reserved(
        self, raw: str
    ) -> None:
        assert extract_instagram_username(raw) is None

    @pytest.mark.parametrize(
        "raw",
        ["a" * 32_000 + " x", "a." * 16_000 + " x", "a-" * 16_000 + " x"],
        ids=["letters", "dotted", "hyphenated"],
    )
    def test_extract_instagram_username_scans_long_text_in_linear_time(
        self, raw: str
    ) -> None:
        """A long run of host-label characters is scanned once, not per offset.

        The embedded-URL pattern used to retry its ``label.`` prefix at every
        start offset, so 32 000 characters took seconds (about four times
        longer per doubling) on the event loop of whoever called it.
        """
        started = time.perf_counter()
        assert extract_instagram_username(raw) is None
        assert time.perf_counter() - started < 0.5

    @pytest.mark.parametrize(
        "raw",
        ["see xinstagram.com/padaria now", "see evil-instagram.com/padaria now"],
    )
    def test_extract_instagram_username_ignores_a_lookalike_host_in_text(
        self, raw: str
    ) -> None:
        assert extract_instagram_username(raw) is None

    def test_extract_instagram_username_finds_a_url_after_long_text(self) -> None:
        raw = "a" * 20_000 + " (https://instagram.com/padaria)"
        assert extract_instagram_username(raw) == "padaria"

    def test_instagram_profile_url_normalizes_and_validates(self) -> None:
        assert (
            instagram_profile_url("@Padaria.Central")
            == "https://www.instagram.com/padaria.central/"
        )
        assert (
            instagram_profile_url("https://instagr.am/Cafe_SP?ref=1")
            == "https://www.instagram.com/cafe_sp/"
        )
        with pytest.raises(ValueError, match="Instagram username"):
            instagram_profile_url("https://instagram.com/reel/ABC/")


class TestInstagramApifyScraper:
    """Test post scraping and profile validation over real and fake clients."""

    @pytest.mark.asyncio
    async def test_scrape_profile_posts_with_mock_transport(self) -> None:
        seen_bodies: list[dict[str, JsonValue]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "1001",
                        "shortCode": "CxYz111",
                        "caption": " Pao quente hoje! ",
                        "displayUrl": "https://cdn.example.com/1.jpg",
                        "timestamp": "2026-05-10T14:30:00.000Z",
                        "url": "https://www.instagram.com/p/CxYz111/",
                        "likesCount": 85,
                        "commentsCount": 9,
                    },
                    {
                        "id": "1002",
                        "shortCode": "CxYz222",
                        "caption": None,
                        "images": ["https://cdn.example.com/2.jpg"],
                        "takenAtTimestamp": 1700000000,
                        "likesCount": -1,
                        "commentsCount": 0,
                    },
                    {"error": "restricted_page"},
                    {
                        "id": "1003",
                        "shortCode": "CxYz333",
                        "caption": "Should be capped",
                    },
                ],
            )

        http = apify_http_client(
            "apify_api_secret",
            retry_policy=RetryPolicy(max_attempts=1),
            transport=httpx.MockTransport(handler),
        )
        async with ApifyClient(http) as client:
            scraper = InstagramApifyScraper(client)
            posts = await scraper.scrape_profile_posts("@Padaria.SP", max_posts=2)

        assert seen_bodies == [
            {
                "directUrls": ["https://www.instagram.com/padaria.sp/"],
                "resultsType": "posts",
                "resultsLimit": 2,
            }
        ]
        assert len(posts) == 2
        assert isinstance(posts[0], InstagramPostSchema)
        assert posts[0].post_id == "1001"
        assert posts[0].shortcode == "CxYz111"
        assert posts[0].caption == "Pao quente hoje!"
        assert posts[0].media_url == "https://cdn.example.com/1.jpg"
        assert posts[0].posted_at == datetime(2026, 5, 10, 14, 30, 0, tzinfo=UTC)
        assert posts[0].post_url == "https://www.instagram.com/p/CxYz111/"
        assert posts[0].likes_count == 85
        assert posts[0].comments_count == 9

        assert posts[1].post_id == "1002"
        assert posts[1].media_url == "https://cdn.example.com/2.jpg"
        assert posts[1].posted_at == datetime.fromtimestamp(1700000000, tz=UTC)
        assert posts[1].post_url == "https://www.instagram.com/p/CxYz222/"
        assert posts[1].likes_count is None
        assert posts[1].comments_count == 0

    @pytest.mark.asyncio
    async def test_scrape_profile_posts_empty_and_validation(self) -> None:
        fake = FakeApifyClient()
        scraper = InstagramApifyScraper(fake)

        assert await scraper.scrape_profile_posts("padaria") == []
        assert fake.recorded_calls == [
            ApifyActorCall(
                actor_id=DEFAULT_INSTAGRAM_POST_ACTOR_ID,
                run_input={
                    "directUrls": ["https://www.instagram.com/padaria/"],
                    "resultsType": "posts",
                    "resultsLimit": 12,
                },
                timeout=None,
            )
        ]

        with pytest.raises(ValueError, match="max_posts"):
            await scraper.scrape_profile_posts("padaria", max_posts=0)

        with pytest.raises(ValueError, match="Instagram username"):
            await scraper.scrape_profile_posts("https://instagram.com/p/ABC/")

    @pytest.mark.asyncio
    async def test_validate_profile_public_private_missing_and_error_item(self) -> None:
        fake = FakeApifyClient()
        fake.enqueue_items(
            [
                {
                    "username": "Cafe.Central",
                    "private": False,
                    "followersCount": 1450,
                    "postsCount": 62,
                }
            ],
            actor_id=DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
        )
        fake.enqueue_items(
            [
                {
                    "username": "conta_fechada",
                    "isPrivate": True,
                    "followers_count": 300,
                    "posts_count": 12,
                }
            ],
            actor_id=DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
        )
        fake.enqueue_items([], actor_id=DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID)
        fake.enqueue_items(
            [
                {
                    "error": "not_found",
                    "errorDescription": "Profile does not exist",
                }
            ],
            actor_id=DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
        )

        scraper = InstagramApifyScraper(fake)

        public_profile = await scraper.validate_profile("@Cafe.Central")
        assert public_profile == InstagramProfileSchema(
            username="cafe.central",
            exists=True,
            is_private=False,
            followers_count=1450,
            posts_count=62,
            errors=[],
        )

        private_profile = await scraper.validate_profile("conta_fechada")
        assert private_profile.exists is True
        assert private_profile.is_private is True
        assert private_profile.followers_count == 300
        assert private_profile.posts_count == 12

        empty_profile = await scraper.validate_profile("nao_existe_1")
        assert empty_profile == InstagramProfileSchema(
            username="nao_existe_1",
            exists=False,
            is_private=False,
            followers_count=None,
            posts_count=None,
            errors=[],
        )

        error_profile = await scraper.validate_profile("nao_existe_2")
        assert error_profile.exists is False
        assert error_profile.errors == ["not_found", "Profile does not exist"]

    @pytest.mark.asyncio
    async def test_scraper_propagates_apify_request_exception(self) -> None:
        fake = FakeApifyClient()
        fake.fail_next(
            ApifyRequestException(
                upstream_status=429,
                actor_id=DEFAULT_INSTAGRAM_POST_ACTOR_ID,
                detail="rate-limit",
            )
        )
        scraper = InstagramApifyScraper(fake)

        with pytest.raises(ApifyRequestException) as exc_info:
            await scraper.scrape_profile_posts("padaria")

        assert exc_info.value.upstream_status == 429
        assert fake.calls == ["run_actor_sync_items"]

    def test_scraper_validates_custom_actor_ids(self) -> None:
        fake = FakeApifyClient()
        scraper = InstagramApifyScraper(
            fake,
            post_actor_id="custom/post-actor",
            profile_actor_id="custom/profile-actor",
        )
        assert scraper.post_actor_id == "custom~post-actor"
        assert scraper.profile_actor_id == "custom~profile-actor"

        with pytest.raises(ValueError, match="actor_id"):
            InstagramApifyScraper(fake, post_actor_id="../escape")


class TestFakeApifyClient:
    """Verify FakeApifyClient queuing, per-actor responses, errors and protocol."""

    @pytest.mark.asyncio
    async def test_exports_and_protocol_satisfaction(self) -> None:
        assert TopFakeApifyClient is FakeApifyClient
        fake = FakeApifyClient()
        assert isinstance(fake, ApifyClientProtocol)

        fake.set_actor_items("apify/custom-actor", [{"value": 1}])
        fake.enqueue_items([{"value": 99}])

        first = await fake.run_actor_sync_items("apify~custom-actor", {"a": 1})
        first[0]["value"] = 0
        second = await fake.run_actor_sync_items("apify~custom-actor", {"a": 2})
        fallback = await fake.run_actor_sync_items("other~actor", {"b": 3})

        assert second == [{"value": 1}]
        assert fallback == [{"value": 99}]
        assert len(fake.recorded_calls) == 3

        fake.set_actor_error(
            "apify/custom-actor",
            ApifyRequestException(upstream_status=503, actor_id="apify~custom-actor"),
        )
        with pytest.raises(ApifyRequestException):
            await fake.run_actor_sync_items("apify~custom-actor", {})

        fake.set_actor_error("apify/custom-actor", None)
        assert await fake.run_actor_sync_items("apify~custom-actor", {}) == [
            {"value": 1}
        ]

        async with fake as ctx:
            assert ctx is fake
        assert fake.closed is True
