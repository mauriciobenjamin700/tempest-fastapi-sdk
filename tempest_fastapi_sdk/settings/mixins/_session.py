"""Session cookie and WebSocket settings mixins."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, field_validator, model_validator
from typing_extensions import TypedDict

from tempest_fastapi_sdk.settings.base import BaseAppSettings

SessionCookieSameSite = Literal["lax", "strict", "none"]
"""The ``SameSite`` values Starlette's ``Response.set_cookie`` accepts."""


class SessionCookieDeleteKwargs(TypedDict, closed=True):
    """Keyword arguments for ``Response.delete_cookie`` on the session cookie.

    Returned by :meth:`SessionSettings.session_cookie_delete_kwargs`.

    Attributes:
        key (str): Cookie name (``SESSION_COOKIE_NAME``).
        path (str): Cookie ``Path`` (``SESSION_COOKIE_PATH``).
        domain (str | None): Cookie ``Domain`` (``SESSION_COOKIE_DOMAIN``).
        secure (bool): ``Secure`` flag (``SESSION_COOKIE_SECURE``).
        httponly (bool): ``HttpOnly`` flag (``SESSION_COOKIE_HTTPONLY``).
        samesite (SessionCookieSameSite): ``SameSite`` policy
            (``SESSION_COOKIE_SAMESITE``).
    """

    key: str
    path: str
    domain: str | None
    secure: bool
    httponly: bool
    samesite: SessionCookieSameSite


class SessionCookieKwargs(TypedDict, closed=True):
    """Keyword arguments for ``Response.set_cookie`` on the session cookie.

    Returned by :meth:`SessionSettings.session_cookie_kwargs`: every key
    of :class:`SessionCookieDeleteKwargs` plus the lifetime.

    Attributes:
        key (str): Cookie name (``SESSION_COOKIE_NAME``).
        path (str): Cookie ``Path`` (``SESSION_COOKIE_PATH``).
        domain (str | None): Cookie ``Domain`` (``SESSION_COOKIE_DOMAIN``).
        secure (bool): ``Secure`` flag (``SESSION_COOKIE_SECURE``).
        httponly (bool): ``HttpOnly`` flag (``SESSION_COOKIE_HTTPONLY``).
        samesite (SessionCookieSameSite): ``SameSite`` policy
            (``SESSION_COOKIE_SAMESITE``).
        max_age (int): Cookie ``Max-Age`` in seconds
            (``SESSION_TTL_SECONDS``).
    """

    key: str
    path: str
    domain: str | None
    secure: bool
    httponly: bool
    samesite: SessionCookieSameSite
    max_age: int


class SessionSettings(BaseAppSettings):
    """Server-side session cookie + storage configuration.

    Consumed by :class:`tempest_fastapi_sdk.sessions.SessionAuth`,
    :class:`tempest_fastapi_sdk.sessions.SessionMiddleware`, and
    :func:`tempest_fastapi_sdk.sessions.make_session_router`. Defaults assume
    HTTPS in production (``SESSION_COOKIE_SECURE=True``) and a
    same-site SaaS topology (``SESSION_COOKIE_SAMESITE="lax"``) —
    relax both only for local HTTP development.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        SESSION_TTL_SECONDS (int): Lifetime of a server-side session.
            Default: ``86400``.
        SESSION_SLIDING (bool): Refresh ``expires_at`` on every request.
            Default: ``True``.
        SESSION_COOKIE_NAME (str): Name of the session cookie.
            Default: ``"tempest_session"``.
        SESSION_COOKIE_DOMAIN (str | None): Cookie ``Domain`` attribute;
            ``None`` scopes to the issuing host. Default: ``None``.
        SESSION_COOKIE_PATH (str): Cookie ``Path`` attribute. Default: ``"/"``.
        SESSION_COOKIE_SECURE (bool): Send the cookie only over HTTPS.
            Default: ``True``.
        SESSION_COOKIE_HTTPONLY (bool): Hide the cookie from page JavaScript.
            Default: ``True``.
        SESSION_COOKIE_SAMESITE (SessionCookieSameSite): Cookie
            ``SameSite`` policy (``lax``/``strict``/``none``, lowercase;
            surrounding whitespace is trimmed, anything else fails at
            construction). Default: ``"lax"``.
        SESSION_ROTATE_ON_LOGIN (bool): Issue a new session id on login.
            Default: ``True``.

    Examples:
        Write and clear the cookie with the two mappers instead of
        repeating the settings at each call site::

            response.set_cookie(value=token, **settings.session_cookie_kwargs())
            response.delete_cookie(**settings.session_cookie_delete_kwargs())
    """

    SESSION_TTL_SECONDS: int = Field(
        default=86_400,
        ge=60,
        title="Session TTL (seconds)",
        description=(
            "Lifetime of a server-side session, in seconds. The cookie's "
            "``Max-Age`` and the store's TTL both track this value. "
            "Defaults to 24 hours."
        ),
        examples=[3600, 86_400, 86_400 * 7],
    )
    SESSION_SLIDING: bool = Field(
        default=True,
        title="Slide TTL on activity",
        description=(
            "When ``True``, every resolved request refreshes "
            "``expires_at`` to ``now + SESSION_TTL_SECONDS`` so an "
            "active user is never logged out. When ``False``, the "
            "session expires exactly at ``created_at + TTL`` even if "
            "the user is online."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_NAME: str = Field(
        default="tempest_session",
        title="Cookie name",
        description=(
            "Name of the ``Set-Cookie`` header value carrying the "
            "plaintext session id. Pick something app-specific in "
            "production so it does not collide with sibling services "
            "on the same domain."
        ),
        examples=["tempest_session", "myapp_sid"],
    )
    SESSION_COOKIE_DOMAIN: str | None = Field(
        default=None,
        title="Cookie domain",
        description=(
            "``Domain`` attribute on the cookie. ``None`` (default) "
            "scopes the cookie to the exact host that issued it; set "
            "to ``.example.com`` to share across subdomains."
        ),
        examples=[None, ".example.com"],
    )
    SESSION_COOKIE_PATH: str = Field(
        default="/",
        title="Cookie path",
        description="``Path`` attribute on the cookie.",
        examples=["/", "/app"],
    )
    SESSION_COOKIE_SECURE: bool = Field(
        default=True,
        title="Cookie Secure flag",
        description=(
            "When ``True`` (default), browsers only send the cookie "
            "over HTTPS. Set to ``False`` ONLY for local plain-HTTP "
            "development."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_HTTPONLY: bool = Field(
        default=True,
        title="Cookie HttpOnly flag",
        description=(
            "When ``True`` (default), JavaScript on the page cannot "
            "read the cookie value — defense against XSS-driven "
            "session theft. There is essentially no reason to set "
            "this to ``False``."
        ),
        examples=[True, False],
    )
    SESSION_COOKIE_SAMESITE: SessionCookieSameSite = Field(
        default="lax",
        title="Cookie SameSite policy",
        description=(
            "``lax`` (default) — sent on top-level cross-site GETs but "
            "not on cross-site POSTs. ``strict`` — never sent on "
            "cross-site requests. ``none`` — sent everywhere, **requires** "
            "``SESSION_COOKIE_SECURE=True``."
        ),
        examples=["lax", "strict", "none"],
    )
    SESSION_ROTATE_ON_LOGIN: bool = Field(
        default=True,
        title="Rotate session id on login",
        description=(
            "When ``True`` (default), :meth:`SessionAuth.login` "
            "issues a brand-new session id even when the same "
            "browser already had one — closes session-fixation "
            "vectors where an attacker plants a known id before login."
        ),
        examples=[True, False],
    )

    @field_validator("SESSION_COOKIE_SAMESITE", mode="before")
    @classmethod
    def _strip_samesite(cls, value: object) -> object:
        """Trim whitespace around ``SESSION_COOKIE_SAMESITE`` before the literal check.

        ``str_strip_whitespace`` only applies to ``str`` fields, and the
        field became a ``Literal`` in this release. Up to v0.300.0 it was
        a ``str`` with a ``pattern``, so ``"lax "`` from a ``.env`` was
        trimmed and accepted; this keeps that value working. Case is
        not folded: ``"Lax"`` was rejected before and still is.

        Args:
            value (object): The raw configured value.

        Returns:
            object: ``value`` stripped when it is a string, unchanged
            otherwise (the literal check then decides).
        """
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _check_samesite_none_needs_secure(self) -> Self:
        """Refuse ``SameSite=none`` on a cookie without ``Secure``, in any environment.

        Browsers drop such a cookie on arrival: Chromium 156 stored the
        ``SameSite=lax`` and the ``SameSite=none; Secure`` session cookies
        and discarded the ``SameSite=none`` one without ``Secure``, so the
        login appears to work and the next request has no session.
        ``TestClient`` keeps the cookie anyway (httpx does not apply the
        rule), which is why the mistake passes a test suite. It is not a
        production-only rule because the cookie is lost in development
        too.

        Returns:
            Self: The settings, unchanged.

        Raises:
            ValueError: When ``SESSION_COOKIE_SAMESITE="none"`` and
                ``SESSION_COOKIE_SECURE=False``; the settings fail to load.
        """
        if self.SESSION_COOKIE_SAMESITE == "none" and not self.SESSION_COOKIE_SECURE:
            raise ValueError(
                "SESSION_COOKIE_SAMESITE=none requires SESSION_COOKIE_SECURE=true: "
                "browsers drop a SameSite=None cookie without Secure"
            )
        return self

    def production_violations(self) -> list[str]:
        """Refuse a session cookie without ``Secure`` or ``HttpOnly`` in production.

        * ``SESSION_COOKIE_SECURE=False`` lets the browser send the session
          id over plain HTTP, where anyone on the path reads it;
        * ``SESSION_COOKIE_HTTPONLY=False`` hands the session id to every
          script on the page, so one XSS steals the session.

        ``SameSite=none`` without ``Secure`` is refused at construction in
        every environment (see ``_check_samesite_none_needs_secure``), so
        it never reaches this list.

        Returns:
            list[str]: The parent's entries plus one per flag turned off.
        """
        violations: list[str] = super().production_violations()
        if not self.SESSION_COOKIE_SECURE:
            violations.append(
                "SESSION_COOKIE_SECURE: off, so the session cookie travels over "
                "plain HTTP"
            )
        if not self.SESSION_COOKIE_HTTPONLY:
            violations.append(
                "SESSION_COOKIE_HTTPONLY: off, so page scripts (and any XSS) can "
                "read the session cookie"
            )
        return violations

    def session_cookie_kwargs(self) -> SessionCookieKwargs:
        """Map these settings onto ``Response.set_cookie`` keyword arguments.

        Carries the cookie name as ``key``, so the call site passes only
        the session id::

            response.set_cookie(value=plaintext, **settings.session_cookie_kwargs())

        ``max_age`` tracks ``SESSION_TTL_SECONDS``, the same lifetime the
        store gives the session.

        Returns:
            SessionCookieKwargs: ``key``, ``max_age``, ``path``,
            ``domain``, ``secure``, ``httponly`` and ``samesite``, typed
            so mypy checks the splat against Starlette's signature.
        """
        return {
            "key": self.SESSION_COOKIE_NAME,
            "max_age": self.SESSION_TTL_SECONDS,
            "path": self.SESSION_COOKIE_PATH,
            "domain": self.SESSION_COOKIE_DOMAIN,
            "secure": self.SESSION_COOKIE_SECURE,
            "httponly": self.SESSION_COOKIE_HTTPONLY,
            "samesite": self.SESSION_COOKIE_SAMESITE,
        }

    def session_cookie_delete_kwargs(self) -> SessionCookieDeleteKwargs:
        """Map these settings onto ``Response.delete_cookie`` keyword arguments.

        A browser only drops a cookie when the deleting ``Set-Cookie``
        names the same ``path`` and ``domain`` it was set with, so both
        come from the same fields :meth:`session_cookie_kwargs` reads,
        together with the ``Secure`` / ``HttpOnly`` / ``SameSite``
        attributes::

            response.delete_cookie(**settings.session_cookie_delete_kwargs())

        Returns:
            SessionCookieDeleteKwargs: ``key``, ``path``, ``domain``,
            ``secure``, ``httponly`` and ``samesite``.
        """
        return {
            "key": self.SESSION_COOKIE_NAME,
            "path": self.SESSION_COOKIE_PATH,
            "domain": self.SESSION_COOKIE_DOMAIN,
            "secure": self.SESSION_COOKIE_SECURE,
            "httponly": self.SESSION_COOKIE_HTTPONLY,
            "samesite": self.SESSION_COOKIE_SAMESITE,
        }


class WebSocketSettings(BaseAppSettings):
    """WebSocket router configuration.

    Consumed by :func:`tempest_fastapi_sdk.websockets.make_websocket_router` and
    :class:`tempest_fastapi_sdk.websockets.WebSocketHub`. Defaults are tuned for
    typical browser ↔ FastAPI deployments — heartbeats every 30s,
    drop after 60s without pong, five concurrent connections per
    user.

    Each attribute below is also the name of the environment variable
    that sets it (matched case-sensitively, no prefix).

    Attributes:
        WS_HEARTBEAT_SECONDS (int): How often the server sends a ping frame.
            Default: ``30``.
        WS_HEARTBEAT_TIMEOUT_SECONDS (int): Max ping-to-pong delay before
            force-close. Default: ``60``.
        WS_MAX_CONNECTIONS_PER_USER (int): Cap on concurrent connections per
            user. Default: ``5``.
        WS_MAX_MESSAGE_BYTES (int): Reject inbound frames larger than this.
            Default: ``65536``.
    """

    WS_HEARTBEAT_SECONDS: int = Field(
        default=30,
        ge=1,
        title="Heartbeat interval (seconds)",
        description=(
            'How often the server sends a ``{"type": "ping"}`` frame '
            "to keep the connection alive through HTTP proxies that "
            "close idle sockets. Pair with "
            "``WS_HEARTBEAT_TIMEOUT_SECONDS`` so a stuck peer is "
            "evicted instead of held open forever."
        ),
        examples=[15, 30, 60],
    )
    WS_HEARTBEAT_TIMEOUT_SECONDS: int = Field(
        default=60,
        ge=1,
        title="Heartbeat timeout (seconds)",
        description=(
            "Maximum delay between the server's ``ping`` and the "
            "matching client ``pong`` before the connection is "
            "force-closed with WebSocket code ``4408``."
        ),
        examples=[30, 60, 120],
    )
    WS_MAX_CONNECTIONS_PER_USER: int = Field(
        default=5,
        ge=1,
        title="Max concurrent connections per user",
        description=(
            "Cap on how many WebSocket connections the same authenticated "
            "user may hold open at once. The oldest connection is closed "
            "with code ``4429`` when the cap is exceeded."
        ),
        examples=[3, 5, 20],
    )
    WS_MAX_MESSAGE_BYTES: int = Field(
        default=64 * 1024,
        ge=1,
        title="Max incoming frame size (bytes)",
        description=(
            "Reject inbound frames larger than this — protects the "
            "process from memory-exhaustion attacks via oversized "
            "messages. The connection is closed with code ``1009`` "
            "(message too big)."
        ),
        examples=[4 * 1024, 64 * 1024, 1024 * 1024],
    )
