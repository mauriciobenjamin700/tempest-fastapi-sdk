# Instagram

Publish photos, Reels, carousels and Stories on a professional Instagram account.
No extra needed.

!!! info "The client comes from `tempest-integrations`"
    The SDK re-exports [`tempest-integrations`](https://mauriciobenjamin700.github.io/tempest-integrations/en/) and adds the settings
    and the exceptions. The limits of each kind of post and the step-by-step flow
    are in the [package's recipe](https://mauriciobenjamin700.github.io/tempest-integrations/en/recipes/instagram/).

Before you start:

- The account must be **Business or Creator**, and you need a Meta app with the
  Instagram product.
- The media must be at a **public HTTPS URL**, because Instagram downloads the
  file. Photos are JPEG. A file in a private bucket goes with a
  [signed URL](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/storage-visibility.md).

## Configure

```python
from tempest_fastapi_sdk.integrations.social.instagram import (
    InstagramClient,
    InstagramOAuthClient,
    instagram_http_client,
)
from tempest_fastapi_sdk.settings import (
    BaseAppSettings,
    EnvironmentSettings,
    InstagramSettings,
)


class AppSettings(EnvironmentSettings, InstagramSettings, BaseAppSettings):
    """The service's settings."""


def build_oauth(settings: AppSettings) -> InstagramOAuthClient:
    """Create the sign-in client."""
    return InstagramOAuthClient(**settings.instagram_oauth_kwargs())


def build_client(settings: AppSettings, access_token: str) -> InstagramClient:
    """Create the client that publishes on the token's account."""
    http = instagram_http_client(**settings.instagram_http_kwargs(access_token))
    return InstagramClient(http, enabled=settings.INSTAGRAM_ENABLED)
```

| Variable | Default | What for |
| --- | --- | --- |
| `INSTAGRAM_CLIENT_ID`, `INSTAGRAM_CLIENT_SECRET` | empty | app credentials. Required with `ENV=production` |
| `INSTAGRAM_ENABLED` | `true` | with `false`, every call raises `IntegrationDisabledException` (`503`) |
| `INSTAGRAM_GRAPH_VERSION` | `v27.0` | API version |
| `INSTAGRAM_TIMEOUT` | `30.0` | seconds per request |

## Connect the account

```python
from tempest_fastapi_sdk.integrations.social.instagram import InstagramOAuthClient

REDIRECT: str = "https://app.example.com/api/instagram/callback"


def consent_url(oauth: InstagramOAuthClient, state: str) -> str:
    """Return the page where the person authorizes the app."""
    return oauth.authorization_url(redirect_uri=REDIRECT, state=state)


async def finish_login(oauth: InstagramOAuthClient, code: str) -> tuple[str, str]:
    """Trade the callback's `code` for the account id and the 60-day token."""
    short = await oauth.exchange_code(code, redirect_uri=REDIRECT)
    token = await oauth.exchange_long_lived_token(short.access_token)
    profile = await oauth.get_profile(token.access_token)
    return profile.user_id, token.access_token
```

!!! warning "Three things your service takes care of"
    - **`state`**: generate a random value, keep it in the session and compare it
      in the callback. Without it, a forged link connects someone else's account.
    - **The token publishes as the account**: store it encrypted and out of the logs.
    - **The token lasts 60 days and there is no refresh token**: renew it with
      `refresh_long_lived_token` in a [periodic task](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md), after
      the first 24 hours and before it expires.

## Publish

```python
from tempest_fastapi_sdk.integrations.social.instagram import (
    InstagramCarouselItemSchema,
    InstagramPublisher,
)

CDN: str = "https://cdn.example.com"


async def publish_launch(client: InstagramPublisher, account: str) -> str:
    """Publish one post of each kind and return the first one's id."""
    post = await client.publish_image_post(
        account, f"{CDN}/photo.jpg", caption="New in", alt_text="New product"
    )
    await client.publish_reel(account, f"{CDN}/reel.mp4", caption="Behind the scenes")
    await client.publish_carousel(
        account,
        [
            InstagramCarouselItemSchema(image_url=f"{CDN}/1.jpg", alt_text="Front"),
            InstagramCarouselItemSchema(video_url=f"{CDN}/2.mp4"),
        ],
        caption="Front and back",
    )
    await client.publish_image_story(account, f"{CDN}/story.jpg")
    return post.media_id
```

`account` is the id the sign-in returned.

Each `publish_*` waits for Instagram to process the media, **up to 5 minutes**.
Call it from a [background task](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/recipes/queue-tasks.md), not from a route.

## Handle errors

Every refusal is an `InstagramApiException`, with pt-BR and en-US text in `default_message_catalog()`.

| Situation | Exception | Your API answers |
| --- | --- | --- |
| invalid or expired token | `InstagramUnauthorizedException` | `502` |
| missing permission, restricted account | `InstagramForbiddenException` | `502` |
| call limit or daily post limit | `InstagramRateLimitException` | `503` |
| file refused or slow | `InstagramMediaProcessingException` | `502` |
| any other reason, or network | `InstagramApiException` | `502` |

```python
from tempest_fastapi_sdk.exceptions import (
    InstagramMediaProcessingException,
    InstagramUnauthorizedException,
)
from tempest_fastapi_sdk.integrations.social.instagram import InstagramPublisher


async def publish_video(client: InstagramPublisher, account: str, url: str) -> str:
    """Publish a Reel and say what to do when it fails."""
    try:
        return (await client.publish_reel(account, url)).media_id
    except InstagramUnauthorizedException:
        return "ask to connect the account again"
    except InstagramMediaProcessingException as exc:
        if exc.reason == "processing_timeout":
            return f"resume container {exc.container_id}"
        return f"file refused: {exc.reason}"
```

!!! warning "A lost answer is not a failure"
    On a network error or a `5xx` with `exc.container_id`, the post may be out.
    Check with `get_container_status` before repeating. That is why the task that
    publishes should not retry automatically.

## Test

```python
import asyncio

from tempest_fastapi_sdk.testing.fakes import FakeInstagramClient


async def test_publishes_the_reel() -> None:
    """The fake waits without sleeping and keeps what was published."""
    client = FakeInstagramClient(polls_until_ready=3)
    await client.publish_reel("17841400000000000", "https://cdn.example.com/r.mp4")
    assert len(client.published) == 1


if __name__ == "__main__":
    asyncio.run(test_publishes_the_reel())
```

`fail_next(...)` and `fail_processing_next()` simulate a refusal.

!!! note "Tested with simulated answers"
    The tests use the answers Meta's documentation shows for v27.0, without
    calling Instagram. Publish a test post on your account before going to
    production.

## Recap

- `InstagramSettings` brings the credentials and the on/off switch.
- Sign-in takes three calls; the token lasts 60 days and can be renewed.
- One method per kind of post, always in the background.
- Lost answer: check before repeating.
- [Full reference](https://mauriciobenjamin700.github.io/tempest-fastapi-sdk/en/reference/integrations-payments/integrations-social-instagram.md).
