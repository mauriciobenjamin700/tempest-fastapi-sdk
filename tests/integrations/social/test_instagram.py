"""What the SDK adds to the package's Instagram client: its exceptions.

The client itself is tested in ``tempest-integrations``.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.exceptions import (
    InstagramApiException,
    InstagramForbiddenException,
    InstagramMediaProcessingException,
    InstagramRateLimitException,
    InstagramUnauthorizedException,
    IntegrationDisabledException,
    default_message_catalog,
)
from tempest_fastapi_sdk.integrations.social.instagram import (
    InstagramClient,
    instagram_http_client,
)
from tempest_fastapi_sdk.testing.fakes import FakeInstagramClient

ACCOUNT: str = "17841400000000000"
PHOTO: str = "https://cdn.example.com/photo.jpg"


def make_client(
    handler: Callable[[httpx.Request], httpx.Response], *, enabled: bool = True
) -> InstagramClient:
    """Build a client that answers from ``handler``."""
    http = instagram_http_client("token", transport=httpx.MockTransport(handler))
    return InstagramClient(http, enabled=enabled)


@pytest.mark.parametrize(
    ("code", "subcode", "kind"),
    [
        (190, None, InstagramUnauthorizedException),
        (10, None, InstagramForbiddenException),
        (9, 2207042, InstagramRateLimitException),
        (9004, 2207052, InstagramMediaProcessingException),
        (2, None, InstagramApiException),
    ],
)
async def test_refusals_arrive_as_sdk_exceptions(
    code: int, subcode: int | None, kind: type[InstagramApiException]
) -> None:
    """A service catches the SDK's classes, whatever raised them."""
    error: dict[str, Any] = {"code": code, "error_subcode": subcode}
    answer = httpx.Response(400, json={"error": error})
    async with make_client(lambda _: answer) as client:
        with pytest.raises(InstagramApiException) as caught:
            await client.publish_image_post(ACCOUNT, PHOTO)
    assert type(caught.value) is kind
    assert caught.value.error_code == code


async def test_kill_switch_raises_the_sdk_exception() -> None:
    """``enabled=False`` keeps answering ``503``."""
    async with make_client(lambda _: httpx.Response(200), enabled=False) as client:
        with pytest.raises(IntegrationDisabledException):
            await client.publish_image_post(ACCOUNT, PHOTO)


async def test_refused_media_answers_translated() -> None:
    """The handler answers the code, in the caller's language."""
    app = FastAPI()
    register_exception_handlers(app, catalog=default_message_catalog())

    @app.post("/posts")
    async def publish() -> None:
        fake = FakeInstagramClient()
        fake.fail_processing_next()
        await fake.publish_reel(ACCOUNT, "https://cdn.example.com/r.mp4")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as http:
        response = await http.post("/posts", headers={"Accept-Language": "pt-BR"})
    assert response.status_code == 502
    body = response.json()
    assert body["code"] == "INSTAGRAM_MEDIA_PROCESSING_ERROR"
    assert body["details"]["reason"] == "unsupported_video_format"
    assert body["detail"] == "O Instagram não conseguiu processar a mídia"
