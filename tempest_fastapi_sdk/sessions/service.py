"""``SessionAuth`` — orchestrates login / logout / rotate on top of a store.

Pairs the password-verify path from
:class:`tempest_fastapi_sdk.utils.PasswordUtils` with a pluggable
:class:`SessionStore` to model an end-to-end session lifecycle:

* ``authenticate(session, email, password)`` — bcrypt-verify the
  credentials against the project's ``UserModel``.
* ``authenticate_credentials(username, password)`` /
  ``login_with_credentials(...)`` — the same step for a service with no
  user table, through a :class:`SessionAuthenticator`
  (:meth:`SessionAuth.from_credentials` wires one fixed pair).
* ``login(user_id, ip=, user_agent=, previous_session_id=)`` —
  mint a fresh session, optionally evict an old one (session-id
  rotation against fixation).
* ``resolve(session_id_plaintext)`` — turn a cookie value into a
  live :class:`Session`, applying the sliding-TTL refresh when
  configured.
* ``revoke(session_id_plaintext)`` — invalidate one session.
* ``revoke_all(user_id)`` — invalidate every session a user owns
  (global logout, password-change wipe, etc.).
* ``list_sessions(user_id, current_session_id=)`` — produce the
  "active devices" summary the UI displays.

The service mints opaque session ids via
:func:`tempest_fastapi_sdk.utils.generate_opaque_token` and stores only
the SHA-256 hash — a leak of the store yields no reusable
sessions. The plaintext is shown to the caller once, who is
responsible for sending it as a cookie.
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.exceptions import (
    NotFoundException,
    UnauthorizedException,
)
from tempest_fastapi_sdk.sessions.authenticator import (
    SessionAuthenticator,
    StaticCredentialAuthenticator,
)
from tempest_fastapi_sdk.sessions.schemas import Session, SessionSummarySchema
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import (
    generate_opaque_token,
    hash_opaque_token,
)
from tempest_fastapi_sdk.utils.password import PasswordUtils

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.sessions.store import SessionStore
    from tempest_fastapi_sdk.settings.mixins import SessionSettings

_PUBLIC_ID_LENGTH: int = 32
"""Hex chars of the hashed session id exposed as its public id.

The public id is what :meth:`SessionAuth.list_sessions` returns and what
:meth:`SessionAuth.revoke_by_public_id` matches, whole, against.
"""


class SessionAuth:
    """Server-side session lifecycle orchestrator.

    Mount one instance per ``FastAPI`` app. Stateless — the only
    state lives in the injected :class:`SessionStore` and the
    project's ``UserModel`` table, or in the :class:`SessionAuthenticator`
    that replaces it.
    """

    def __init__(
        self,
        *,
        user_model: type[BaseUserModel] | None = None,
        store: SessionStore,
        settings: SessionSettings,
        passwords: PasswordUtils | None = None,
        authenticator: SessionAuthenticator | None = None,
        require_verified_email: bool = False,
    ) -> None:
        """Initialize the service.

        Pass exactly one of ``user_model`` and ``authenticator``.

        Args:
            user_model (type[BaseUserModel] | None): Concrete user model
                (typically ``src.db.models.UserModel``) used to
                resolve email → password hash on ``authenticate``.
            store (SessionStore): Persistence backend
                (:class:`MemorySessionStore` or
                :class:`RedisSessionStore`).
            settings (SessionSettings): TTL / cookie / rotation
                flags driving the lifecycle.
            passwords (PasswordUtils | None): Override for tests.
                ``None`` builds a ``PasswordUtils()`` here when
                ``user_model`` is given (so a missing ``[auth]`` extra
                fails at boot, not at the first login), and only on first
                access of :attr:`passwords` otherwise — the
                ``authenticator=`` mode never verifies a hash, so it does
                not need the extra.
            authenticator (SessionAuthenticator | None): Credential verifier
                for a service with no user table, used by
                :meth:`authenticate_credentials`. See
                :meth:`from_credentials` for the single fixed pair.
            require_verified_email (bool): Make :meth:`authenticate` refuse
                an account without ``email_verified_at``. Pass
                ``settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` to keep one
                rule across the JSON, page and session logins; this service
                does not read ``AuthSettings`` on its own.

        Raises:
            ValueError: When both or neither of ``user_model`` and
                ``authenticator`` are given.
            ImportError: When ``user_model`` is given without
                ``passwords`` and the ``[auth]`` extra (bcrypt) is not
                installed.
        """
        if (user_model is None) == (authenticator is None):
            raise ValueError(
                "SessionAuth needs exactly one of user_model= (a user table) "
                "or authenticator= (e.g. SessionAuth.from_credentials(...))"
            )
        self.user_model: type[BaseUserModel] | None = user_model
        self.authenticator: SessionAuthenticator | None = authenticator
        self.store: SessionStore = store
        self.settings: SessionSettings = settings
        self.require_verified_email: bool = require_verified_email
        self._passwords: PasswordUtils | None = passwords
        if passwords is None and user_model is not None:
            self._passwords = PasswordUtils()

    @property
    def passwords(self) -> PasswordUtils:
        """The bcrypt helper :meth:`authenticate` verifies hashes with.

        Built in ``__init__`` for the ``user_model=`` mode; otherwise on
        first access when none was injected, and cached. Only the
        ``user_model=`` path reads it, so a service built with
        ``authenticator=`` (for instance through :meth:`from_credentials`)
        runs without bcrypt installed.

        Returns:
            PasswordUtils: The injected helper, or the lazily built one.

        Raises:
            ImportError: When none was injected and the ``[auth]`` extra
                (bcrypt) is not installed.
        """
        if self._passwords is None:
            self._passwords = PasswordUtils()
        return self._passwords

    @passwords.setter
    def passwords(self, value: PasswordUtils) -> None:
        """Replace the bcrypt helper.

        Args:
            value (PasswordUtils): The helper :meth:`authenticate` uses
                from now on.
        """
        self._passwords = value

    @classmethod
    def from_credentials(
        cls,
        username: str,
        password: str | SecretStr,
        *,
        store: SessionStore,
        settings: SessionSettings,
        user_id: UUID | None = None,
    ) -> SessionAuth:
        """Build a service that accepts one fixed username / password pair.

        For a service whose only account is a credential from the
        environment (a root user guarding an admin panel). The pair is
        checked by :class:`StaticCredentialAuthenticator`, which compares
        both halves in constant time.

        Args:
            username (str): The accepted username.
            password (str | SecretStr): The accepted password.
            store (SessionStore): Session persistence backend.
            settings (SessionSettings): TTL / cookie / rotation flags.
            user_id (UUID | None): Owner written on every session.
                ``None`` derives a stable id from ``username`` (see
                :data:`STATIC_CREDENTIAL_NAMESPACE`).

        Returns:
            SessionAuth: A service to call
            :meth:`login_with_credentials` on.

        Raises:
            ValueError: When ``username`` or ``password`` is empty.
        """
        return cls(
            authenticator=StaticCredentialAuthenticator(
                username,
                password,
                user_id=user_id,
            ),
            store=store,
            settings=settings,
        )

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def authenticate(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
    ) -> BaseUserModel:
        """Validate credentials and return the matching user row.

        Every refusal pays one bcrypt verification: an unknown address
        is checked against a throwaway hash
        (:meth:`~tempest_fastapi_sdk.utils.PasswordUtils.dummy_verify`) and an
        inactive account's password is verified before the
        ``is_active`` check, so neither branch answers faster than a
        wrong password.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Account email.
            password (str): Plaintext password.

        Returns:
            BaseUserModel: The authenticated user.

        Raises:
            UnauthorizedException: On any failure — wrong password,
                missing user, inactive user. The message is
                deliberately generic so the response body does not
                tell them apart.
            EmailNotVerifiedException: When ``require_verified_email`` is on
                and the right password opens an account whose address was
                never proven (``403``).
            RuntimeError: When the service was built with
                ``authenticator=`` instead of ``user_model=``.
        """
        if self.user_model is None:
            raise RuntimeError(
                "SessionAuth was built with authenticator=; "
                "call authenticate_credentials() instead"
            )
        normalized = email.strip().lower()
        result = await session.execute(
            select(self.user_model).where(self.user_model.email == normalized),
        )
        user_obj = result.scalar_one_or_none()
        if user_obj is None:
            await self.passwords.dummy_verify_async(password)
            raise UnauthorizedException(message="invalid email or password")
        if not await self.passwords.verify_async(password, user_obj.hashed_password):
            raise UnauthorizedException(message="invalid email or password")
        if not account_is_live(user_obj):
            raise UnauthorizedException(message="invalid email or password")
        if self.require_verified_email and user_obj.email_verified_at is None:
            from tempest_fastapi_sdk.auth.exceptions import EmailNotVerifiedException

            raise EmailNotVerifiedException(message_key="EMAIL_NOT_VERIFIED")
        user_obj.last_login_at = utcnow()
        await session.flush()
        await session.refresh(user_obj)
        return user_obj

    async def authenticate_credentials(self, username: str, password: str) -> UUID:
        """Verify ``username`` / ``password`` through the configured authenticator.

        Args:
            username (str): The submitted username.
            password (str): The submitted plaintext password.

        Returns:
            UUID: The id the session should belong to.

        Raises:
            UnauthorizedException: When the authenticator rejects the pair.
            RuntimeError: When the service was built with ``user_model=``
                — that path goes through :meth:`authenticate`, which needs
                a database session.
        """
        if self.authenticator is None:
            raise RuntimeError(
                "SessionAuth was built with user_model=; "
                "call authenticate(session, email=..., password=...) instead"
            )
        return await self.authenticator.authenticate(username, password)

    async def login_with_credentials(
        self,
        username: str,
        password: str,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
        previous_session_id: str | None = None,
    ) -> tuple[Session, str]:
        """Verify the credentials, then open a session for their owner.

        :meth:`authenticate_credentials` followed by :meth:`login`, the
        whole login step of an HTML form handler.

        Args:
            username (str): The submitted username.
            password (str): The submitted plaintext password.
            ip (str | None): Client IP.
            user_agent (str | None): Raw User-Agent header.
            previous_session_id (str | None): Plaintext cookie the
                request already carried, revoked when
                ``SESSION_ROTATE_ON_LOGIN`` is ``True``.

        Returns:
            tuple[Session, str]: The persisted session and the plaintext
            id for ``Set-Cookie``.

        Raises:
            UnauthorizedException: When the credentials do not match.
                No session is created and ``previous_session_id`` is
                left alone.
            RuntimeError: When the service was built with ``user_model=``.
        """
        user_id = await self.authenticate_credentials(username, password)
        return await self.login(
            user_id=user_id,
            ip=ip,
            user_agent=user_agent,
            previous_session_id=previous_session_id,
        )

    # ------------------------------------------------------------------
    # Session lifecycle
    # ------------------------------------------------------------------

    async def login(
        self,
        *,
        user_id: UUID,
        ip: str | None = None,
        user_agent: str | None = None,
        previous_session_id: str | None = None,
        amr: Sequence[str] = (),
    ) -> tuple[Session, str]:
        """Mint a brand-new session for ``user_id``.

        When :attr:`SessionSettings.SESSION_ROTATE_ON_LOGIN` is
        ``True`` (default) and ``previous_session_id`` is provided,
        the previous session is evicted before the new one is
        issued — closes the session-fixation attack window.

        Args:
            user_id (UUID): The user the session belongs to.
            ip (str | None): Client IP (resolve via
                :func:`tempest_fastapi_sdk.utils.get_client_ip`).
            user_agent (str | None): Raw User-Agent header.
            previous_session_id (str | None): Plaintext cookie value
                of the session being replaced. Pass it when a
                request already carries a session cookie — typical
                during step-up login. Ignored when
                ``SESSION_ROTATE_ON_LOGIN`` is ``False``.
            amr (Sequence[str]): RFC 8176 methods the login proved, stored
                in :attr:`Session.amr` with the session's first write —
                ``("pwd",)`` after a password, ``("pwd", "otp")`` after a
                second factor. Defaults to none recorded.

        Returns:
            tuple[Session, str]: The persisted session row and the
            plaintext id to ship via ``Set-Cookie``. The plaintext
            is **not** persisted — losing it means logging the user
            out.
        """
        if self.settings.SESSION_ROTATE_ON_LOGIN and previous_session_id is not None:
            await self.revoke(previous_session_id)
        plaintext, session_hash = generate_opaque_token()
        now = utcnow()
        session = Session(
            session_id=session_hash,
            user_id=user_id,
            created_at=now,
            expires_at=now + timedelta(seconds=self.settings.SESSION_TTL_SECONDS),
            last_seen_at=now,
            ip=ip,
            user_agent=user_agent,
            data={},
            amr=list(amr),
        )
        await self.store.set(session)
        return session, plaintext

    async def resolve(self, session_id_plaintext: str) -> Session | None:
        """Look up + (optionally) refresh a session by its cookie value.

        Returns ``None`` when the cookie does not match a live
        session — middleware / dependencies treat that as
        "unauthenticated".

        The refresh (``last_seen_at`` and, under ``SESSION_SLIDING``, the
        new ``expires_at``) is written through
        :meth:`SessionStore.touch`, which updates the session only while
        it still exists. A :meth:`revoke` or :meth:`revoke_all` that runs
        between this method's read and its write therefore wins: the
        write is dropped and the call returns ``None``. A store without
        ``touch`` (written against the protocol before it existed) falls
        back to :meth:`SessionStore.set` and emits a
        :class:`DeprecationWarning`, because that fallback cannot make
        revocation stick.

        Args:
            session_id_plaintext (str): Raw cookie value.

        Returns:
            Session | None: The resolved session, or ``None``.
        """
        session_hash = hash_opaque_token(session_id_plaintext)
        session = await self.store.get(session_hash)
        if session is None:
            return None
        now = utcnow()
        session.last_seen_at = now
        if self.settings.SESSION_SLIDING:
            session.expires_at = now + timedelta(
                seconds=self.settings.SESSION_TTL_SECONDS,
            )
        touch = getattr(self.store, "touch", None)
        if touch is None:
            warnings.warn(
                f"{type(self.store).__name__} has no touch(); SessionAuth.resolve "
                "falls back to set(), which can re-create a session revoked "
                "while the request was in flight. Implement "
                "SessionStore.touch().",
                DeprecationWarning,
                stacklevel=2,
            )
            await self.store.set(session)
            return session
        if not await touch(session):
            return None
        return session

    async def revoke(self, session_id_plaintext: str) -> None:
        """Invalidate one session by its plaintext id. Idempotent.

        Args:
            session_id_plaintext (str): The raw identifier from the cookie.
        """
        session_hash = hash_opaque_token(session_id_plaintext)
        await self.store.delete(session_hash)

    async def revoke_all(self, user_id: UUID) -> int:
        """Invalidate every session for ``user_id``. Returns count revoked.

        Args:
            user_id (UUID): Owner of the sessions.

        Returns:
            int: How many sessions were removed.
        """
        return await self.store.delete_by_user(user_id)

    async def list_sessions(
        self,
        user_id: UUID,
        *,
        current_session_id_plaintext: str | None = None,
    ) -> list[SessionSummarySchema]:
        """Return public-safe summaries of ``user_id``'s sessions.

        Args:
            user_id (UUID): Owner whose sessions to list.
            current_session_id_plaintext (str | None): Optional
                plaintext cookie of the session resolving the
                current request — used to set ``is_current=True``
                on the matching row.

        Returns:
            list[SessionSummarySchema]: One entry per live
            session, oldest first.
        """
        current_hash: str | None = None
        if current_session_id_plaintext is not None:
            current_hash = hash_opaque_token(current_session_id_plaintext)
        sessions = await self.store.list_by_user(user_id)
        summaries: list[SessionSummarySchema] = []
        for session in sessions:
            summaries.append(
                SessionSummarySchema(
                    id=session.session_id[:_PUBLIC_ID_LENGTH],
                    created_at=session.created_at,
                    expires_at=session.expires_at,
                    last_seen_at=session.last_seen_at,
                    ip=session.ip,
                    user_agent=session.user_agent,
                    is_current=(session.session_id == current_hash),
                )
            )
        return summaries

    async def revoke_by_public_id(self, user_id: UUID, public_id: str) -> Session:
        """Revoke one session belonging to ``user_id`` via its public id.

        The public id is the 32-char prefix of the hashed session
        id (see :class:`SessionSummarySchema`), and it must match
        **whole**: an earlier version revoked the first session whose
        hash merely *started with* ``public_id``, so ``"3"`` (or ``""``)
        revoked whichever of the user's sessions sorted first (#1007).
        The match scans the user's live sessions — fast in practice
        because users rarely have more than a handful.

        Raises:
            NotFoundException: When no live session of ``user_id``
                has exactly ``public_id`` as its public id.

        Args:
            user_id (UUID): Owner of the sessions.
            public_id (str): Public id of the session to act on.

        Returns:
            Session: The revoked session, so the caller can tell whether
                it was its own.
        """
        sessions = await self.store.list_by_user(user_id)
        for session in sessions:
            if session.session_id[:_PUBLIC_ID_LENGTH] == public_id:
                await self.store.delete(session.session_id)
                return session
        raise NotFoundException(message="session not found")


__all__: list[str] = ["SessionAuth"]
