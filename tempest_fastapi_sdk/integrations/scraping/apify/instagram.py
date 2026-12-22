"""Instagram scraping adapter and pure username/URL helpers built on Apify.

Provides:

* Pure helpers (:func:`extract_instagram_username` and
  :func:`instagram_profile_url`) that normalize handles and Instagram URLs
  while rejecting reserved routes and invalid characters.
* Typed Pydantic schemas (:class:`InstagramPostSchema` and
  :class:`InstagramProfileSchema`).
* :class:`InstagramApifyScraper`, which delegates actor execution to any
  :class:`~tempest_fastapi_sdk.integrations.scraping.apify.ApifyClientProtocol`
  (including :class:`ApifyClient` and ``FakeApifyClient``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import urlparse

from pydantic import Field, JsonValue

from tempest_fastapi_sdk.integrations.scraping.apify.client import (
    ApifyClientProtocol,
    normalize_actor_id,
)
from tempest_fastapi_sdk.schemas.base import BaseSchema

DEFAULT_INSTAGRAM_POST_ACTOR_ID: str = "apify~instagram-scraper"
"""Default Apify actor ID used by :meth:`InstagramApifyScraper.scrape_profile_posts`."""

DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID: str = "apify~instagram-profile-scraper"
"""Default Apify actor ID used by :meth:`InstagramApifyScraper.validate_profile`."""

INSTAGRAM_RESERVED_PATHS: frozenset[str] = frozenset(
    {
        "about",
        "accounts",
        "api",
        "ar",
        "blog",
        "call",
        "challenge",
        "channel",
        "create",
        "developer",
        "developers",
        "direct",
        "directory",
        "download",
        "emails",
        "explore",
        "graphql",
        "help",
        "jobs",
        "legal",
        "lite",
        "locations",
        "login",
        "logout",
        "nametag",
        "notifications",
        "oauth",
        "p",
        "press",
        "privacy",
        "reel",
        "reels",
        "safety",
        "security",
        "session",
        "settings",
        "shop",
        "shopping",
        "signup",
        "static",
        "store",
        "stories",
        "support",
        "tags",
        "terms",
        "tv",
        "web",
        "your_activity",
    }
)
"""Top-level Instagram URL path segments that do not identify a user profile."""

_INSTAGRAM_HOSTS: frozenset[str] = frozenset({"instagram.com", "instagr.am"})
_INSTAGRAM_USERNAME_RE: re.Pattern[str] = re.compile(
    r"^[a-z0-9_](?:[a-z0-9._]{0,28}[a-z0-9_])?$"
)
_EMBEDDED_INSTAGRAM_URL_RE: re.Pattern[str] = re.compile(
    r"(?<![a-z0-9.-])(?:https?://)?(?:[a-z0-9-]+\.)*"
    r"(?:instagram\.com|instagr\.am)/[^\s\"'<>)\]]+",
    re.IGNORECASE,
)
"""An Instagram URL embedded in free text.

The lookbehind lets a match start only where a hostname can start, never in
the middle of a label: without it the ``label.`` prefix was retried at every
offset of a long run of label characters, which made the scan quadratic in
the input (32 000 characters took seconds), and ``xinstagram.com/handle``
matched as if it were ``instagram.com/handle``.
"""


def _is_instagram_host(host: str) -> bool:
    """Return whether ``host`` belongs to Instagram.

    Args:
        host (str): Lowercased URL hostname without port.

    Returns:
        bool: ``True`` for ``instagram.com``, ``instagr.am`` and their
        subdomains.
    """
    return host in _INSTAGRAM_HOSTS or any(
        host.endswith(f".{domain}") for domain in _INSTAGRAM_HOSTS
    )


def _validate_normalized_username(candidate: str) -> str | None:
    """Validate a stripped, lowercased candidate Instagram username.

    Args:
        candidate (str): Candidate username without leading ``@``.

    Returns:
        str | None: Normalized username when valid, otherwise ``None``.
    """
    if not candidate or ".." in candidate:
        return None
    if not _INSTAGRAM_USERNAME_RE.fullmatch(candidate):
        return None
    if candidate in INSTAGRAM_RESERVED_PATHS:
        return None
    return candidate


def _extract_from_url(raw_url: str) -> str | None:
    """Extract a username from an Instagram URL string.

    Args:
        raw_url (str): URL with or without an ``http://`` / ``https://``
            scheme.

    Returns:
        str | None: Lowercased username, or ``None`` when the URL does not
        point to a valid Instagram profile.
    """
    candidate_url: str = (
        raw_url if "://" in raw_url else f"https://{raw_url.lstrip('/')}"
    )
    parsed = urlparse(candidate_url)
    host: str = (parsed.hostname or "").lower()
    if not _is_instagram_host(host):
        return None
    segments: list[str] = [seg for seg in parsed.path.split("/") if seg]
    if not segments:
        return None
    first_segment: str = segments[0].lstrip("@").lower()
    return _validate_normalized_username(first_segment)


def extract_instagram_username(text: str) -> str | None:
    """Extract and normalize an Instagram username from a URL, ``@handle`` or handle.

    Accepts ``https://www.instagram.com/<handle>/``, ``instagr.am/<handle>``,
    schemeless ``instagram.com/<handle>``, ``@handle``, plain ``handle``, or
    short text containing an Instagram profile URL. Rejects generic Instagram
    routes (such as ``p``, ``reel``, ``reels``, ``stories``, ``explore``,
    ``accounts``, ``direct``, ``tv``), non-Instagram URLs, emails, consecutive
    dots, leading/trailing dots, and characters outside ``[a-z0-9._]``.

    Args:
        text (str): Raw user-supplied handle, URL, or text snippet.

    Returns:
        str | None: Normalized lowercase username (1 to 30 characters), or
        ``None`` when no valid Instagram username can be extracted.
    """
    stripped: str = text.strip()
    if not stripped:
        return None

    has_whitespace: bool = any(ch.isspace() for ch in stripped)
    if not has_whitespace:
        if "://" in stripped:
            return _extract_from_url(stripped)
        lowered: str = stripped.lower()
        if any(
            lowered.startswith(prefix)
            for prefix in (
                "instagram.com/",
                "www.instagram.com/",
                "m.instagram.com/",
                "instagr.am/",
                "www.instagr.am/",
            )
        ):
            return _extract_from_url(stripped)
        if "/" in stripped or "?" in stripped or "#" in stripped:
            return None
        handle: str = stripped[1:] if stripped.startswith("@") else stripped
        if "@" in handle:
            return None
        return _validate_normalized_username(handle.lower())

    for match in _EMBEDDED_INSTAGRAM_URL_RE.finditer(stripped):
        cleaned_url: str = match.group(0).rstrip(".,;:!?")
        extracted: str | None = _extract_from_url(cleaned_url)
        if extracted is not None:
            return extracted
    return None


def instagram_profile_url(username: str) -> str:
    """Build the canonical HTTPS profile URL for an Instagram username.

    Normalizes ``username`` via :func:`extract_instagram_username` so inputs
    like ``"@MyShop"`` or ``"https://instagram.com/MyShop/"`` produce the
    canonical URL ``"https://www.instagram.com/myshop/"``.

    Args:
        username (str): Instagram handle or profile URL.

    Returns:
        str: Canonical profile URL ``https://www.instagram.com/{username}/``.

    Raises:
        ValueError: When ``username`` cannot be normalized to a valid
            Instagram username.
    """
    normalized: str | None = extract_instagram_username(username)
    if normalized is None:
        raise ValueError(f"invalid Instagram username: {username!r}")
    return f"https://www.instagram.com/{normalized}/"


class InstagramPostSchema(BaseSchema):
    """Normalized Instagram post scraped from an Apify actor dataset.

    Attributes:
        post_id (str): Stable identifier reported by Apify or Instagram.
        shortcode (str | None): Public post shortcode (the segment after
            ``/p/`` or ``/reel/``).
        caption (str | None): Post caption text, when present.
        media_url (str | None): Primary image or video URL reported by the
            actor.
        posted_at (datetime | None): UTC publication timestamp, when present.
        post_url (str | None): Canonical post URL.
        likes_count (int | None): Non-negative like count, or ``None`` when
            unavailable or hidden (Apify reports ``-1`` for hidden counts).
        comments_count (int | None): Non-negative comment count, or ``None``
            when unavailable.
    """

    post_id: str = Field(
        title="Post ID",
        description="Unique identifier of the Instagram post.",
        examples=["3456789012345678901"],
    )
    shortcode: str | None = Field(
        default=None,
        title="Shortcode",
        description="Instagram shortcode used in the public post URL.",
        examples=["CxYz123AbCd"],
    )
    caption: str | None = Field(
        default=None,
        title="Caption",
        description="Text caption attached to the post.",
        examples=["Fresh sourdough out of the oven."],
    )
    media_url: str | None = Field(
        default=None,
        title="Media URL",
        description="Primary display image or video URL for the post.",
        examples=["https://cdn.example.com/post.jpg"],
    )
    posted_at: datetime | None = Field(
        default=None,
        title="Posted at",
        description="Publication timestamp in UTC.",
    )
    post_url: str | None = Field(
        default=None,
        title="Post URL",
        description="Public Instagram URL pointing to the post.",
        examples=["https://www.instagram.com/p/CxYz123AbCd/"],
    )
    likes_count: int | None = Field(
        default=None,
        ge=0,
        title="Likes count",
        description="Like count when publicly visible, otherwise None.",
        examples=[120],
    )
    comments_count: int | None = Field(
        default=None,
        ge=0,
        title="Comments count",
        description="Comment count when publicly visible, otherwise None.",
        examples=[14],
    )


class InstagramProfileSchema(BaseSchema):
    """Normalized Instagram profile validation result from Apify.

    Attributes:
        username (str): Normalized lowercase Instagram username.
        exists (bool): Whether the profile exists according to Apify.
        is_private (bool): Whether the profile is private.
        followers_count (int | None): Follower count when reported.
        posts_count (int | None): Post count when reported.
        errors (list[str]): Upstream actor-level error codes or descriptions
            returned in dataset items (empty on a clean hit).
    """

    username: str = Field(
        title="Username",
        description="Normalized lowercase Instagram username.",
        examples=["padaria.central"],
    )
    exists: bool = Field(
        title="Exists",
        description="Whether the Instagram profile exists.",
        examples=[True],
    )
    is_private: bool = Field(
        default=False,
        title="Is private",
        description="Whether the Instagram profile is marked private.",
        examples=[False],
    )
    followers_count: int | None = Field(
        default=None,
        ge=0,
        title="Followers count",
        description="Follower count reported by the actor.",
        examples=[2450],
    )
    posts_count: int | None = Field(
        default=None,
        ge=0,
        title="Posts count",
        description="Total posts count reported by the actor.",
        examples=[87],
    )
    errors: list[str] = Field(
        default_factory=list,
        title="Errors",
        description="Actor-reported error codes or descriptions, if any.",
        examples=[[]],
    )


def _first_str(item: Mapping[str, JsonValue], *keys: str) -> str | None:
    """Return the first non-empty string found among ``keys`` in ``item``.

    Args:
        item (Mapping[str, JsonValue]): Raw dataset item.
        *keys (str): Candidate field names checked in order.

    Returns:
        str | None: Stripped string value, or ``None`` when absent or empty.
    """
    for key in keys:
        value: JsonValue = item.get(key)
        if isinstance(value, str):
            stripped: str = value.strip()
            if stripped:
                return stripped
    return None


def _first_non_negative_int(
    item: Mapping[str, JsonValue],
    *keys: str,
) -> int | None:
    """Return the first non-negative integer found among ``keys`` in ``item``.

    Negative sentinels (such as Apify's ``-1`` for hidden likes) and booleans
    are ignored and return ``None``.

    Args:
        item (Mapping[str, JsonValue]): Raw dataset item.
        *keys (str): Candidate field names checked in order.

    Returns:
        int | None: Parsed non-negative integer, or ``None``.
    """
    for key in keys:
        value: JsonValue = item.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, int):
            return value if value >= 0 else None
        if isinstance(value, float) and value.is_integer():
            as_int: int = int(value)
            return as_int if as_int >= 0 else None
    return None


def _parse_timestamp(value: JsonValue) -> datetime | None:
    """Parse an ISO-8601 string or Unix timestamp into a UTC ``datetime``.

    Args:
        value (JsonValue): Raw timestamp value from a dataset item.

    Returns:
        datetime | None: Timezone-aware UTC datetime, or ``None`` when absent
        or unparseable.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        raw: str = value.strip()
        if not raw:
            return None
        iso_candidate: str = f"{raw[:-1]}+00:00" if raw.endswith("Z") else raw
        try:
            parsed: datetime = datetime.fromisoformat(iso_candidate)
        except ValueError:
            return None
        return (
            parsed.replace(tzinfo=UTC)
            if parsed.tzinfo is None
            else parsed.astimezone(UTC)
        )
    return None


def _first_media_url(item: Mapping[str, JsonValue]) -> str | None:
    """Extract the primary media URL from a scraped Instagram post item.

    Args:
        item (Mapping[str, JsonValue]): Raw dataset item.

    Returns:
        str | None: Primary display/media/video URL or first image entry.
    """
    direct: str | None = _first_str(
        item,
        "displayUrl",
        "mediaUrl",
        "media_url",
        "videoUrl",
        "video_url",
    )
    if direct is not None:
        return direct
    images: JsonValue = item.get("images")
    if isinstance(images, list):
        for entry in images:
            if isinstance(entry, str) and entry.strip():
                return entry.strip()
    return None


def _parse_post_item(item: Mapping[str, JsonValue]) -> InstagramPostSchema | None:
    """Convert one raw Apify dataset item into :class:`InstagramPostSchema`.

    Error-only items without a post identifier or shortcode return ``None``.

    Args:
        item (Mapping[str, JsonValue]): Raw dataset item dictionary.

    Returns:
        InstagramPostSchema | None: Parsed post schema, or ``None`` when the
        item does not describe a post.
    """
    shortcode: str | None = _first_str(item, "shortCode", "shortcode")
    raw_id: JsonValue = item.get("id")
    post_id: str | None = (
        str(raw_id).strip()
        if isinstance(raw_id, int) and not isinstance(raw_id, bool)
        else _first_str(item, "id", "postId", "post_id")
    )
    resolved_id: str | None = post_id or shortcode
    if resolved_id is None:
        return None

    post_url: str | None = _first_str(item, "url", "postUrl", "post_url")
    if post_url is None and shortcode is not None:
        post_url = f"https://www.instagram.com/p/{shortcode}/"

    raw_ts: JsonValue = None
    for ts_key in ("timestamp", "takenAtTimestamp", "postedAt", "posted_at"):
        if item.get(ts_key) is not None:
            raw_ts = item.get(ts_key)
            break

    return InstagramPostSchema(
        post_id=resolved_id,
        shortcode=shortcode,
        caption=_first_str(item, "caption"),
        media_url=_first_media_url(item),
        posted_at=_parse_timestamp(raw_ts),
        post_url=post_url,
        likes_count=_first_non_negative_int(item, "likesCount", "likes_count"),
        comments_count=_first_non_negative_int(item, "commentsCount", "comments_count"),
    )


def _collect_item_errors(item: Mapping[str, JsonValue]) -> list[str]:
    """Collect deduplicated error strings from a profile scraper dataset item.

    Args:
        item (Mapping[str, JsonValue]): Raw dataset item dictionary.

    Returns:
        list[str]: Ordered list of unique non-empty error messages.
    """
    collected: list[str] = []
    for key in ("error", "errorDescription"):
        value: JsonValue = item.get(key)
        if isinstance(value, str) and value.strip():
            text: str = value.strip()
            if text not in collected:
                collected.append(text)
    raw_errors: JsonValue = item.get("errors")
    if isinstance(raw_errors, list):
        for entry in raw_errors:
            if isinstance(entry, str) and entry.strip():
                text = entry.strip()
                if text not in collected:
                    collected.append(text)
    return collected


class InstagramApifyScraper:
    """High-level Instagram scraper built over an Apify client.

    Translates Instagram usernames into Apify actor inputs and parses dataset
    items into :class:`InstagramPostSchema` and :class:`InstagramProfileSchema`.
    HTTP and transport failures from the underlying client are never swallowed
    and propagate as :class:`~tempest_fastapi_sdk.exceptions.ApifyRequestException`.

    Example:
        >>> client = ApifyClient(apify_http_client("apify_api_secret"))
        >>> scraper = InstagramApifyScraper(client)
        >>> posts = await scraper.scrape_profile_posts("@instagram", max_posts=5)
    """

    def __init__(
        self,
        client: ApifyClientProtocol,
        *,
        post_actor_id: str = DEFAULT_INSTAGRAM_POST_ACTOR_ID,
        profile_actor_id: str = DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID,
    ) -> None:
        """Initialize the Instagram scraper.

        Args:
            client (ApifyClientProtocol): Real :class:`ApifyClient` or
                ``FakeApifyClient``.
            post_actor_id (str): Apify actor used by
                :meth:`scrape_profile_posts`.
            profile_actor_id (str): Apify actor used by
                :meth:`validate_profile`.

        Raises:
            ValueError: When either configured actor ID fails validation.
        """
        self._client: ApifyClientProtocol = client
        self.post_actor_id: str = normalize_actor_id(post_actor_id)
        self.profile_actor_id: str = normalize_actor_id(profile_actor_id)

    async def scrape_profile_posts(
        self,
        username: str,
        *,
        max_posts: int = 12,
    ) -> list[InstagramPostSchema]:
        """Scrape recent posts from an Instagram profile.

        Args:
            username (str): Instagram handle or profile URL.
            max_posts (int): Maximum number of posts to request and return.

        Returns:
            list[InstagramPostSchema]: Parsed posts, or ``[]`` when the actor
            returns no post items.

        Raises:
            ValueError: When ``username`` is invalid or ``max_posts`` is not
                positive.
            ApifyRequestException: Propagated when the underlying Apify
                request fails.
        """
        if max_posts <= 0:
            raise ValueError("max_posts must be positive")
        profile_url: str = instagram_profile_url(username)
        run_input: dict[str, JsonValue] = {
            "directUrls": [profile_url],
            "resultsType": "posts",
            "resultsLimit": max_posts,
        }
        raw_items: list[dict[str, JsonValue]] = await self._client.run_actor_sync_items(
            self.post_actor_id, run_input
        )
        posts: list[InstagramPostSchema] = []
        for item in raw_items:
            parsed: InstagramPostSchema | None = _parse_post_item(item)
            if parsed is not None:
                posts.append(parsed)
                if len(posts) >= max_posts:
                    break
        return posts

    async def validate_profile(self, username: str) -> InstagramProfileSchema:
        """Validate whether an Instagram profile exists and inspect its metadata.

        Args:
            username (str): Instagram handle or profile URL.

        Returns:
            InstagramProfileSchema: Normalized profile existence, privacy,
            counts and any actor-reported errors.

        Raises:
            ValueError: When ``username`` is invalid.
            ApifyRequestException: Propagated when the underlying Apify
                request fails.
        """
        normalized: str | None = extract_instagram_username(username)
        if normalized is None:
            raise ValueError(f"invalid Instagram username: {username!r}")

        run_input: dict[str, JsonValue] = {"usernames": [normalized]}
        raw_items: list[dict[str, JsonValue]] = await self._client.run_actor_sync_items(
            self.profile_actor_id, run_input
        )
        if not raw_items:
            return InstagramProfileSchema(
                username=normalized,
                exists=False,
                is_private=False,
                followers_count=None,
                posts_count=None,
                errors=[],
            )

        item: Mapping[str, JsonValue] = raw_items[0]
        errors: list[str] = _collect_item_errors(item)
        has_profile_signals: bool = any(
            item.get(field) is not None
            for field in (
                "id",
                "followersCount",
                "followers_count",
                "postsCount",
                "posts_count",
                "private",
                "isPrivate",
                "is_private",
            )
        )

        explicit_exists: JsonValue = item.get("exists")
        if isinstance(explicit_exists, bool):
            exists: bool = explicit_exists
        elif errors and not has_profile_signals:
            exists = False
        else:
            exists = True

        raw_private: JsonValue = (
            item.get("private")
            if item.get("private") is not None
            else item.get("isPrivate")
            if item.get("isPrivate") is not None
            else item.get("is_private")
        )
        is_private: bool = bool(raw_private) if isinstance(raw_private, bool) else False

        item_username: str | None = _first_str(item, "username")
        resolved_username: str = (
            item_username.lstrip("@").lower()
            if item_username is not None
            else normalized
        )

        return InstagramProfileSchema(
            username=resolved_username,
            exists=exists,
            is_private=is_private,
            followers_count=_first_non_negative_int(
                item, "followersCount", "followers_count"
            ),
            posts_count=_first_non_negative_int(item, "postsCount", "posts_count"),
            errors=errors,
        )


__all__: list[str] = [
    "DEFAULT_INSTAGRAM_POST_ACTOR_ID",
    "DEFAULT_INSTAGRAM_PROFILE_ACTOR_ID",
    "INSTAGRAM_RESERVED_PATHS",
    "InstagramApifyScraper",
    "InstagramPostSchema",
    "InstagramProfileSchema",
    "extract_instagram_username",
    "instagram_profile_url",
]
