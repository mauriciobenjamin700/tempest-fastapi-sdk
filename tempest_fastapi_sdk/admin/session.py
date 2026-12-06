"""Session cookie store backing the admin login flow."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from tempest_fastapi_sdk.utils._constant_time import constant_time_equal
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from starlette.requests import Request
    from starlette.responses import Response

    from tempest_fastapi_sdk.api.cookies import SameSite
    from tempest_fastapi_sdk.utils.throttle import ThrottleBackend

logger = logging.getLogger(__name__)

ADMIN_SESSION_MAX_AGE_SECONDS: int = 60 * 60 * 8
"""Default lifetime of an admin session cookie (8 hours)."""

ADMIN_SESSION_REVOKED_PREFIX: str = "admin-session-revoked:"
"""Key prefix under which :class:`AdminSessionRevocations` marks a session."""

ADMIN_SUBMISSION_NONCE_PREFIX: str = "admin-submission-nonce:"
"""Key prefix under which :class:`AdminSubmissionNonces` records a used nonce."""

ADMIN_SUBMISSION_NONCE_MAX_LENGTH: int = 64
"""Longest nonce accepted; :func:`secrets.token_urlsafe` (32) yields 43 chars."""

ADMIN_CREDENTIAL_DIGEST_SALT: bytes = b"tempest-admin-credential"
"""HMAC salt for :func:`admin_credential_digest`, distinct from the cookie's."""


def _new_session_id() -> str:
    """Return a fresh random admin session id.

    Returns:
        str: A URL-safe random token.
    """
    return secrets.token_urlsafe(16)


def _same_site_policy(value: str) -> SameSite:
    """Match a ``SameSite`` policy, ignoring case.

    Starlette's ``set_cookie`` asserts the lower-cased value is one of the
    three policies, so a typo used to surface as an ``AssertionError`` on
    the first login instead of when the store was built (#837). ``"Lax"``
    and ``"STRICT"`` keep working and are stored lower-cased, which is the
    spelling written into the ``Set-Cookie`` header.

    Args:
        value (str): The policy as given to the constructor.

    Returns:
        SameSite: ``"lax"``, ``"strict"`` or ``"none"``.

    Raises:
        ValueError: When ``value`` is none of the three, in any case.
    """
    lowered = value.lower() if isinstance(value, str) else value
    if lowered == "lax":
        return "lax"
    if lowered == "strict":
        return "strict"
    if lowered == "none":
        return "none"
    raise ValueError(
        f"same_site must be one of 'lax', 'strict' or 'none'; got {value!r}",
    )


def _require_itsdangerous() -> Any:
    """Import :mod:`itsdangerous` lazily.

    Returns:
        Any: The ``itsdangerous`` module.

    Raises:
        ImportError: When the ``[admin]`` extra is not installed.
    """
    try:
        import itsdangerous
    except ImportError as exc:
        raise ImportError(
            "Admin sessions require the [admin] extra. "
            "Install with `pip install tempest-fastapi-sdk[admin]`."
        ) from exc
    return itsdangerous


@dataclass(slots=True)
class AdminSession:
    """Authenticated admin session payload stored in the cookie.

    Attributes:
        principal_id (str): Identifier returned by
            :meth:`AdminAuthBackend.principal_id` at login.
        issued_at (float): Unix timestamp when the session was issued.
        csrf_token (str): Per-session CSRF token; required on all
            POST submissions inside the admin.
        mfa_pending (bool): ``True`` after the password step when the
            principal has MFA enabled but has not yet passed the TOTP
            challenge. A pending session grants NO access to admin
            pages — it only authorizes the ``/mfa`` challenge.
        session_id (str): Random id of this session, the handle
            :class:`AdminSessionRevocations` marks on logout. A fresh one
            is drawn for every new session; a cookie issued before the
            field existed decodes to ``""`` and cannot be revoked.
        credential_digest (str): :func:`admin_credential_digest` of the
            principal's credential fingerprint at sign-in. The router
            compares it on every request, so a password (or MFA secret)
            change ends every session issued before it. ``""`` when the
            backend exposes no fingerprint.
    """

    principal_id: str
    issued_at: float
    csrf_token: str
    mfa_pending: bool = False
    session_id: str = field(default_factory=_new_session_id)
    credential_digest: str = ""

    def to_payload(self) -> dict[str, Any]:
        """Serialize the session for cookie storage.

        Returns:
            dict[str, Any]: A JSON-serializable dict.
        """
        return {
            "pid": self.principal_id,
            "iat": self.issued_at,
            "csrf": self.csrf_token,
            "mfap": self.mfa_pending,
            "sid": self.session_id,
            "cfp": self.credential_digest,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> AdminSession | None:
        """Build a session from a deserialized cookie payload.

        Args:
            payload (dict[str, Any]): The decoded cookie value.

        Returns:
            AdminSession | None: The parsed session, or ``None`` when
            the payload is malformed.
        """
        try:
            return cls(
                principal_id=str(payload["pid"]),
                issued_at=float(payload["iat"]),
                csrf_token=str(payload["csrf"]),
                mfa_pending=bool(payload.get("mfap", False)),
                session_id=str(payload.get("sid", "")),
                credential_digest=str(payload.get("cfp", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None


class SessionStore(ABC):
    """Abstract storage for admin sessions.

    Implementations encode/decode the session payload to/from the
    response and request. The default
    :class:`SignedCookieSessionStore` writes a signed JSON cookie.
    """

    @abstractmethod
    def load(self, request: Request) -> AdminSession | None:
        """Return the active session for ``request`` or ``None``.

        Args:
            request (Request): The inbound request.

        Returns:
            AdminSession | None: The session, or ``None`` when absent
            or invalid.
        """

    @abstractmethod
    def save(self, response: Response, session: AdminSession) -> None:
        """Attach ``session`` to ``response``.

        Args:
            response (Response): The outbound response.
            session (AdminSession): The session to persist.
        """

    @abstractmethod
    def clear(self, response: Response) -> None:
        """Remove any active session from ``response``.

        Args:
            response (Response): The outbound response.
        """


class SignedCookieSessionStore(SessionStore):
    """Default session store using a single signed JSON cookie.

    The cookie is signed with HMAC-SHA256 via :mod:`itsdangerous` so
    tampered payloads are rejected. Cookies are scoped to ``HttpOnly``
    + ``SameSite=Lax`` and may be flagged ``Secure`` for HTTPS
    deployments; signed payloads also carry their own expiration via
    the ``max_age`` argument passed to ``loads``.

    Args:
        secret_key (str): Shared secret used to sign the cookie. MUST
            be at least 32 bytes; production deployments should source
            it from a secrets manager.
        cookie_name (str): Cookie name. Defaults to ``"tempest_admin"``.
        max_age_seconds (int): Session lifetime; cookies older than
            this are rejected by :meth:`load`.
        secure (bool): Whether to flag the cookie ``Secure``. Default
            ``True`` — disable in local-only HTTP setups.
        same_site (SameSite): ``SameSite`` policy — ``"lax"`` (default),
            ``"strict"`` or ``"none"``, matched ignoring case and stored
            lower-cased.
        path (str): Cookie path. Defaults to ``"/admin"``.
    """

    def __init__(
        self,
        secret_key: str,
        *,
        cookie_name: str = "tempest_admin",
        max_age_seconds: int = ADMIN_SESSION_MAX_AGE_SECONDS,
        secure: bool = True,
        same_site: SameSite = "lax",
        path: str = "/admin",
    ) -> None:
        """Initialize the store.

        Args:
            secret_key (str): The signing key.
            cookie_name (str): Cookie name.
            max_age_seconds (int): Session lifetime.
            secure (bool): Whether to set ``Secure``.
            same_site (SameSite): ``SameSite`` policy, matched ignoring
                case.
            path (str): Cookie path scope.

        Raises:
            ValueError: When ``secret_key`` is empty or too short, or
                ``same_site`` is not ``"lax"``, ``"strict"`` or ``"none"``.
            ImportError: When the ``[admin]`` extra is not installed.
        """
        if not secret_key or len(secret_key) < 32:
            raise ValueError(
                "secret_key must be at least 32 bytes long",
            )
        policy = _same_site_policy(same_site)
        itsdangerous = _require_itsdangerous()
        self._signer = itsdangerous.TimestampSigner(
            secret_key,
            salt="tempest-admin-session",
        )
        self.cookie_name: str = cookie_name
        self.max_age_seconds: int = max_age_seconds
        self.secure: bool = secure
        self.same_site: SameSite = policy
        self.path: str = path

    def load(self, request: Request) -> AdminSession | None:
        """Decode and validate the inbound session cookie.

        Args:
            request (Request): The inbound request.

        Returns:
            AdminSession | None: The session, or ``None`` when the
            cookie is absent, expired or tampered with.
        """
        raw = request.cookies.get(self.cookie_name)
        if not raw:
            return None
        itsdangerous = _require_itsdangerous()
        try:
            decoded = self._signer.unsign(
                raw,
                max_age=self.max_age_seconds,
            )
        except itsdangerous.BadSignature as exc:
            logger.debug("Rejected admin session cookie: %s", exc)
            return None
        try:
            payload = json.loads(decoded.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(payload, dict):
            return None
        return AdminSession.from_payload(payload)

    def save(self, response: Response, session: AdminSession) -> None:
        """Sign and attach the session cookie to ``response``.

        Args:
            response (Response): The outbound response.
            session (AdminSession): The session to persist.
        """
        encoded = json.dumps(session.to_payload(), separators=(",", ":"))
        signed = self._signer.sign(encoded.encode("utf-8")).decode("ascii")
        response.set_cookie(
            self.cookie_name,
            signed,
            max_age=self.max_age_seconds,
            httponly=True,
            secure=self.secure,
            samesite=self.same_site,
            path=self.path,
        )

    def clear(self, response: Response) -> None:
        """Expire the session cookie.

        Args:
            response (Response): The outbound response.
        """
        response.delete_cookie(
            self.cookie_name,
            path=self.path,
        )

    def issue(
        self,
        principal_id: str,
        csrf_token: str,
        *,
        mfa_pending: bool = False,
    ) -> AdminSession:
        """Build a new session ready to :meth:`save`.

        Args:
            principal_id (str): Identifier of the authenticated user.
            csrf_token (str): CSRF token to bind to the session.
            mfa_pending (bool): Whether the session still needs to pass
                the TOTP challenge before granting access.

        Returns:
            AdminSession: The fresh session.
        """
        return AdminSession(
            principal_id=principal_id,
            issued_at=utcnow().timestamp(),
            csrf_token=csrf_token,
            mfa_pending=mfa_pending,
        )


def admin_credential_digest(secret_key: str, fingerprint: str | None) -> str:
    """Bind a principal's credential fingerprint to the admin secret.

    The cookie carries this digest, never the fingerprint itself (for
    :class:`~tempest_fastapi_sdk.admin.auth.UserModelAuthBackend` the
    fingerprint contains the password hash). Keyed with ``secret_key``, so
    a cookie holder cannot test guesses against it.

    Args:
        secret_key (str): The admin signing key.
        fingerprint (str | None): What
            :meth:`~tempest_fastapi_sdk.admin.auth.AdminAuthBackend.credential_fingerprint`
            returned. ``None`` means the backend binds nothing.

    Returns:
        str: 32 hex characters, or ``""`` when ``fingerprint`` is ``None``.
    """
    if fingerprint is None:
        return ""
    return hmac.new(
        secret_key.encode("utf-8"),
        ADMIN_CREDENTIAL_DIGEST_SALT + b"\x00" + fingerprint.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:32]


class AdminSessionRevocations:
    """Server-side list of admin sessions ended by logout.

    The default admin cookie is stateless: clearing it on logout only asks
    the browser to forget it, and a copy taken earlier would keep working
    until ``max_age``. ``POST /logout`` therefore marks the session's
    :attr:`AdminSession.session_id` here, and every request checks the mark
    before trusting the cookie. A mark lives as long as the cookie could,
    then expires on its own.

    Storage is any :class:`~tempest_fastapi_sdk.utils.throttle.ThrottleBackend`
    — the same shape ``redis.asyncio.Redis`` and
    :class:`~tempest_fastapi_sdk.utils.throttle.InMemoryThrottleBackend`
    have. The in-memory one is per process: behind more than one worker or
    replica, pass the Redis client so a logout served by one is seen by all.
    """

    def __init__(
        self,
        backend: ThrottleBackend,
        *,
        ttl_seconds: int = ADMIN_SESSION_MAX_AGE_SECONDS,
    ) -> None:
        """Initialize the list.

        Args:
            backend (ThrottleBackend): Key/value storage with ``incr``,
                ``expire`` and ``get``.
            ttl_seconds (int): How long a mark is kept; at least the
                session lifetime.
        """
        self.backend: ThrottleBackend = backend
        self.ttl_seconds: int = ttl_seconds

    async def revoke(self, session: AdminSession) -> None:
        """Mark ``session`` as ended. A session without an id is skipped.

        Args:
            session (AdminSession): The session being logged out.
        """
        if not session.session_id:
            return
        key = f"{ADMIN_SESSION_REVOKED_PREFIX}{session.session_id}"
        await self.backend.incr(key)
        await self.backend.expire(key, self.ttl_seconds)

    async def is_revoked(self, session: AdminSession) -> bool:
        """Whether ``session`` was ended by a logout.

        Args:
            session (AdminSession): The session the request carries.

        Returns:
            bool: ``True`` when a mark exists for its id.
        """
        if not session.session_id:
            return False
        key = f"{ADMIN_SESSION_REVOKED_PREFIX}{session.session_id}"
        return await self.backend.get(key) is not None


class AdminSubmissionNonces:
    """Single-use tokens that stop a reloaded ``POST`` from running twice.

    A form whose answer is the ``POST`` itself — the page that shows a new
    API key once — is resubmitted by the browser on reload, and before #739
    that ran the handler again and minted a second key. Each such form now
    carries a nonce (:meth:`issue`); the ``POST`` calls :meth:`consume`
    before running, and only the first call for a nonce gets ``True``.

    ``consume`` is one ``incr`` on the same
    :class:`~tempest_fastapi_sdk.utils.throttle.ThrottleBackend` the session
    revocations use, so the check is atomic and, with the Redis client
    passed to :class:`AdminSessionRevocations`, shared across workers. With
    the default in-memory backend it is per process: a resend that lands on
    another worker runs again.
    """

    def __init__(self, backend: ThrottleBackend, *, ttl_seconds: int) -> None:
        """Initialize the store.

        Args:
            backend (ThrottleBackend): Key/value storage with ``incr``,
                ``expire`` and ``get``.
            ttl_seconds (int): How long a used nonce is remembered; at least
                the session lifetime, since a form cannot outlive it.
        """
        self.backend: ThrottleBackend = backend
        self.ttl_seconds: int = ttl_seconds

    @staticmethod
    def issue() -> str:
        """Return a fresh nonce for a form.

        Returns:
            str: A URL-safe random token.
        """
        return secrets.token_urlsafe(32)

    async def consume(self, session: AdminSession, nonce: str) -> bool:
        """Mark ``nonce`` used for ``session``; ``True`` only the first time.

        Args:
            session (AdminSession): The session submitting the form; the key
                is scoped to it so one operator's nonce never collides with
                another's.
            nonce (str): The value the form carried.

        Returns:
            bool: ``True`` when this is the first submission of the nonce,
            ``False`` for a resubmission, an empty value or one longer than
            :data:`ADMIN_SUBMISSION_NONCE_MAX_LENGTH`.
        """
        if not nonce or len(nonce) > ADMIN_SUBMISSION_NONCE_MAX_LENGTH:
            return False
        key = f"{ADMIN_SUBMISSION_NONCE_PREFIX}{session.session_id}:{nonce}"
        count = await self.backend.incr(key)
        await self.backend.expire(key, self.ttl_seconds)
        return count == 1


ADMIN_LOGIN_CSRF_COOKIE: str = "tempest_admin_login_csrf"
"""Cookie carrying the signed pre-login CSRF token of ``/login``."""

ADMIN_LOGIN_CSRF_MAX_AGE_SECONDS: int = 60 * 60
"""How long a login form stays submittable after it was rendered.

An hour covers a form left open in a tab while the operator looks up the
password; an older submission is refused and the form re-rendered with a
fresh token, at the cost of one retry.
"""

ADMIN_LOGIN_CSRF_SALT: str = "tempest-admin-login-csrf"
"""``itsdangerous`` salt, distinct from the session cookie's.

A signed session cookie must never verify as a login token and vice
versa, even though both are signed with the same ``secret_key``.
"""


class AdminLoginCSRF:
    """CSRF token for the login form, which runs before any session exists.

    Every other admin form checks the token stored in the session. The
    login form cannot: there is no session yet, and without a token a page
    on another site could make an operator's browser post the
    **attacker's** credentials to ``/login`` — the response sets the admin
    cookie, and the operator ends up working in the attacker's account
    (login CSRF). ``SameSite=Lax`` does not prevent it: it restricts which
    cookies a cross-site POST **sends**, not the cookie its response sets.

    The token is random, signed with a timestamp into a short-lived cookie
    scoped to the admin prefix, and repeated in a hidden form field; the
    submit compares the two in constant time. A cross-site page cannot
    read the cookie, so it cannot fill the field.

    Independent of the configured :class:`SessionStore`, so a deployment
    that swaps the store keeps the protection.
    """

    def __init__(
        self,
        secret_key: str,
        *,
        secure: bool = True,
        path: str = "/admin",
        max_age_seconds: int = ADMIN_LOGIN_CSRF_MAX_AGE_SECONDS,
    ) -> None:
        """Initialize the signer.

        Args:
            secret_key (str): The admin signing key; at least 32 bytes,
                the rule :class:`SignedCookieSessionStore` applies.
            secure (bool): Whether to flag the cookie ``Secure``.
            path (str): Cookie path scope — the admin prefix.
            max_age_seconds (int): How long a rendered form stays valid.

        Raises:
            ValueError: When ``secret_key`` is empty or too short.
            ImportError: When the ``[admin]`` extra is not installed.
        """
        if not secret_key or len(secret_key) < 32:
            raise ValueError(
                "secret_key must be at least 32 bytes long",
            )
        itsdangerous = _require_itsdangerous()
        self._signer = itsdangerous.TimestampSigner(
            secret_key,
            salt=ADMIN_LOGIN_CSRF_SALT,
        )
        self.secure: bool = secure
        self.path: str = path
        self.max_age_seconds: int = max_age_seconds

    def current(self, request: Request) -> str | None:
        """Return the token the request's cookie carries, if still valid.

        Args:
            request (Request): The inbound request.

        Returns:
            str | None: The token, or ``None`` when the cookie is absent,
            expired or tampered with.
        """
        raw = request.cookies.get(ADMIN_LOGIN_CSRF_COOKIE)
        if not raw:
            return None
        itsdangerous = _require_itsdangerous()
        try:
            return str(
                self._signer.unsign(raw, max_age=self.max_age_seconds).decode(
                    "ascii",
                ),
            )
        except (itsdangerous.BadSignature, UnicodeDecodeError) as exc:
            logger.debug("Rejected admin login CSRF cookie: %s", exc)
            return None

    def issue(self, request: Request) -> str:
        """Return the token to embed in the form being rendered.

        Reuses the request's valid token, so two tabs on the login page do
        not invalidate each other; mints a new one otherwise.

        Args:
            request (Request): The inbound request.

        Returns:
            str: The token for the hidden field.
        """
        return self.current(request) or secrets.token_urlsafe(32)

    def attach(self, response: Response, token: str) -> None:
        """Set the signed cookie carrying ``token`` on ``response``.

        Re-signing on every render restarts the expiry, so a form that
        was just re-rendered after an error is good for the full window.

        Args:
            response (Response): The outbound response.
            token (str): The token embedded in the form.
        """
        signed = self._signer.sign(token.encode("ascii")).decode("ascii")
        response.set_cookie(
            ADMIN_LOGIN_CSRF_COOKIE,
            signed,
            max_age=self.max_age_seconds,
            httponly=True,
            secure=self.secure,
            samesite="lax",
            path=self.path,
        )

    def verify(self, request: Request, submitted: str) -> bool:
        """Check the submitted field against the cookie, in constant time.

        Args:
            request (Request): The inbound request.
            submitted (str): The ``csrf_token`` form field.

        Returns:
            bool: ``True`` only when the cookie is valid and matches.
        """
        expected = self.current(request)
        if expected is None or not submitted:
            return False
        return constant_time_equal(expected, submitted)

    def clear(self, response: Response) -> None:
        """Drop the pre-login cookie once a session exists.

        Args:
            response (Response): The outbound response.
        """
        response.delete_cookie(ADMIN_LOGIN_CSRF_COOKIE, path=self.path)


__all__: list[str] = [
    "ADMIN_CREDENTIAL_DIGEST_SALT",
    "ADMIN_LOGIN_CSRF_COOKIE",
    "ADMIN_LOGIN_CSRF_MAX_AGE_SECONDS",
    "ADMIN_LOGIN_CSRF_SALT",
    "ADMIN_SESSION_MAX_AGE_SECONDS",
    "ADMIN_SESSION_REVOKED_PREFIX",
    "ADMIN_SUBMISSION_NONCE_MAX_LENGTH",
    "ADMIN_SUBMISSION_NONCE_PREFIX",
    "AdminLoginCSRF",
    "AdminSession",
    "AdminSessionRevocations",
    "AdminSubmissionNonces",
    "SessionStore",
    "SignedCookieSessionStore",
    "admin_credential_digest",
]
