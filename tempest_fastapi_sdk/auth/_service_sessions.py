"""JWT pairs, refresh-token rotation and session revocation of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from tempest_fastapi_sdk.auth._service_core import revoke_user_refresh_tokens
from tempest_fastapi_sdk.auth._service_mail import AuthMailFlows
from tempest_fastapi_sdk.auth.guards import (
    require_active,
)
from tempest_fastapi_sdk.exceptions import (
    ExpiredTokenException,
    InvalidTokenException,
)
from tempest_fastapi_sdk.utils._signature import accepts_keyword
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import (
    generate_opaque_token,
    hash_opaque_token,
)
from tempest_fastapi_sdk.utils.token_types import (
    ACCESS_TOKEN_TYPE,
    AMR_CLAIM,
    PASSWORD_AMR,
    REFRESH_TOKEN_TYPE,
    token_amr,
)

if TYPE_CHECKING:
    from collections.abc import (
        Awaitable,
        Callable,
        Sequence,
    )
    from typing import Any

    from sqlalchemy import CursorResult

    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_refresh_token_model import (
        BaseUserRefreshTokenModel,
    )

_LOGGER: logging.Logger = logging.getLogger("tempest_fastapi_sdk.auth.service")


class AuthSessionFlows(AuthMailFlows):
    """JWT pairs, refresh-token rotation and session revocation of
    :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    def issue_jwt_pair(
        self,
        user: BaseUserModel,
        *,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> tuple[str, str]:
        """Return a stateless ``(access, refresh)`` JWT pair.

        Both tokens are signed JWTs with no DB persistence — this is
        the **legacy** issuance path, kept for back-compat and used
        whenever ``refresh_token_model`` is not wired. When a
        refresh-token model *is* wired, prefer :meth:`issue_token_pair`,
        which mints an opaque DB-backed refresh token instead.

        Args:
            user (BaseUserModel): The authenticated user.
            amr (Sequence[str] | None): RFC 8176 methods the session was
                authenticated with, stamped as ``amr`` on both tokens so a
                refresh repeats them. Defaults to
                :data:`~tempest_fastapi_sdk.utils.PASSWORD_AMR`. ``None`` omits
                the claim (an origin nobody recorded).

        Returns:
            tuple[str, str]: ``(access_token, refresh_token)`` — both
            stateless JWTs.
        """
        access = self._encode_access(user, amr=amr)
        refresh = self._encode_refresh(user, amr=amr)
        return access, refresh

    def _encode_access(
        self,
        user: BaseUserModel,
        *,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> str:
        """Sign a short-lived access JWT carrying ``sub`` + ``email``.

        The ``typ`` claim is what stops the other tokens minted with this
        same secret — the refresh token and the MFA-pending token — from
        being replayed as an access token against a route guard that only
        reads ``sub``. See
        :mod:`tempest_fastapi_sdk.utils.token_types`.

        The ``amr`` claim (RFC 8176) says how the session was authenticated,
        which is what :func:`~tempest_fastapi_sdk.api.make_mfa_required_dependency`
        reads to tell a password-only session from one that passed MFA.

        Args:
            user (BaseUserModel): The authenticated user.
            amr (Sequence[str] | None): The methods to stamp; ``None`` omits
                the claim.

        Returns:
            str: The signed access token.
        """
        claims: dict[str, Any] = {
            "sub": str(user.id),
            "email": user.email,
            "typ": ACCESS_TOKEN_TYPE,
        }
        if amr is not None:
            claims[AMR_CLAIM] = list(amr)
        return self.jwt.encode(
            claims,
            ttl=timedelta(seconds=self.jwt_settings.JWT_ACCESS_TTL_SECONDS),
        )

    def _encode_refresh(
        self,
        user: BaseUserModel,
        *,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> str:
        """Sign a long-lived stateless refresh JWT.

        Carries both ``typ`` and the historical ``refresh: True`` marker:
        the former is what the request guards check, the latter keeps a
        token issued by this version exchangeable at ``/auth/refresh`` by a
        service still running an older SDK during a rolling deploy. The
        ``amr`` it carries is what :meth:`refresh_tokens` copies onto the
        next pair, so a refresh never promotes the session.

        Args:
            user (BaseUserModel): The authenticated user.
            amr (Sequence[str] | None): The methods to stamp; ``None`` omits
                the claim.

        Returns:
            str: The signed refresh token.
        """
        claims: dict[str, Any] = {
            "sub": str(user.id),
            "refresh": True,
            "typ": REFRESH_TOKEN_TYPE,
        }
        if amr is not None:
            claims[AMR_CLAIM] = list(amr)
        return self.jwt.encode(
            claims,
            ttl=timedelta(seconds=self.jwt_settings.JWT_REFRESH_TTL_SECONDS),
        )

    async def issue_token_pair(
        self,
        session: AsyncSession,
        user: BaseUserModel,
        *,
        family_id: UUID | None = None,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> tuple[str, str]:
        """Issue an ``(access, refresh)`` pair, DB-backed when configured.

        This is the issuance path the bundled router uses at every
        login-equivalent step (login / signup-auto-activate /
        activation / password-reset / mfa-verify). Its shape depends
        on whether a refresh-token model is wired:

        * **``refresh_token_model`` set** — the access token is a
          stateless JWT, the refresh token is an **opaque** value
          persisted (hashed) as a single-use row. ``family_id`` ties
          the new token to a rotation lineage; ``None`` starts a fresh
          family (a brand-new login).
        * **``refresh_token_model`` is ``None``** — falls back to
          :meth:`issue_jwt_pair`, the legacy stateless behavior.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The new
                refresh row is added + flushed (the caller owns the
                commit).
            user (BaseUserModel): The authenticated user.
            family_id (UUID | None): Existing rotation lineage to
                attach the new token to. ``None`` starts a new family.
            amr (Sequence[str] | None): RFC 8176 methods the session was
                authenticated with. Stamped as ``amr`` on the access token
                and stored with the refresh token, so every rotation repeats
                it. Defaults to :data:`~tempest_fastapi_sdk.utils.PASSWORD_AMR`;
                the bundled router passes
                :data:`~tempest_fastapi_sdk.utils.MFA_AMR` after the second
                factor. ``None`` omits the claim.

        Returns:
            tuple[str, str]: ``(access_token, refresh_token)`` — the
            ``refresh_token`` is plaintext (opaque) or a JWT depending
            on configuration. The plaintext opaque token is surfaced
            exactly once; only its hash is persisted.
        """
        access = self._encode_access(user, amr=amr)
        if self.refresh_token_model is None:
            return access, self._encode_refresh(user, amr=amr)
        refresh = await self._issue_refresh_record(
            session, user_id=user.id, family_id=family_id, amr=amr
        )
        return access, refresh

    async def _issue_pair_with_amr(
        self,
        session: AsyncSession,
        user: BaseUserModel,
        *,
        family_id: UUID | None,
        amr: Sequence[str] | None,
    ) -> tuple[str, str]:
        """Call :meth:`issue_token_pair` with ``amr``, if the override takes it.

        A subclass that overrides ``issue_token_pair`` with the signature it
        had before ``amr`` existed would fail with ``TypeError`` on every
        refresh and OAuth login. Calling it without the keyword falls back to
        the override's own default — :data:`PASSWORD_AMR` when it delegates
        to ``super()`` —, which never claims a second factor the session did
        not prove.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The authenticated user.
            family_id (UUID | None): Rotation lineage to attach to.
            amr (Sequence[str] | None): The methods to stamp.

        Returns:
            tuple[str, str]: ``(access_token, refresh_token)``.
        """
        if accepts_keyword(self.issue_token_pair, "amr"):
            return await self.issue_token_pair(
                session, user, family_id=family_id, amr=amr
            )
        return await self.issue_token_pair(session, user, family_id=family_id)

    async def refresh_tokens(
        self,
        session: AsyncSession,
        *,
        refresh_token: str,
    ) -> tuple[BaseUserModel, str, str]:
        """Exchange a valid refresh token for a brand-new ``(access, refresh)`` pair.

        The password-less counterpart to :meth:`login`: the caller
        proves their identity with the long-lived refresh token
        (returned at login / signup / activation / reset / mfa-verify)
        instead of an email + password. The resolved user must be
        **active** and a fresh pair is minted — both tokens rotate, so
        the caller should persist the new refresh token and discard the
        old one.

        Behavior depends on whether a refresh-token model is wired:

        * **``refresh_token_model`` set (DB-backed)** — the opaque
          token is looked up by hash. A token that is unknown, expired
          or already revoked is rejected with ``401``. Replaying an
          already-**rotated** token (``used_at`` set) is treated as a
          stolen-token signal: the **entire family** is revoked and the
          call raises ``401``. On success the presented token is marked
          ``used_at`` and a new opaque token is minted in the same
          family. The database decides the rotation in one conditional
          ``UPDATE`` (:meth:`_spend_refresh_record`), so two concurrent
          redemptions of one token yield one new pair and one ``401``
          that revokes the family — never two live descendants.
        * **``refresh_token_model`` is ``None`` (stateless / legacy)** —
          the refresh JWT is decoded and must carry the ``refresh``
          claim, so a stolen *access* token can't be replayed here.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            refresh_token (str): The long-lived refresh token.

        Returns:
            tuple[BaseUserModel, str, str]: ``(user, access_token,
            refresh_token)`` — the resolved user and the new pair.

        Raises:
            ExpiredTokenException: Stateless mode only — when the JWT is
                past its ``exp`` claim (HTTP 401).
            InvalidTokenException: When the token is unknown, malformed,
                expired, revoked, reused, or not a refresh token
                (HTTP 401).
            NotFoundException: When the subject references no user.
            ForbiddenException: When the resolved user is inactive, or
                when ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is on and its
                address was never proven.
        """
        if self.refresh_token_model is None:
            claims = self._decode_refresh_claims(refresh_token)
            user = await self.get_user(claims["sub"], session)
            require_active(user, exception=self.inactive_account_error)
            self.require_verified_login(user)
            if accepts_keyword(self.issue_jwt_pair, "amr"):
                access, refresh = self.issue_jwt_pair(user, amr=token_amr(claims))
            else:
                access, refresh = self.issue_jwt_pair(user)
            return user, access, refresh

        record = await self._spend_refresh_record(session, refresh_token)
        family_id = record.family_id
        family_amr = tuple(record.amr.split()) if record.amr else None
        user = await self.get_user(record.user_id, session)
        require_active(user, exception=self.inactive_account_error)
        self.require_verified_login(user)
        access, refresh = await self._issue_pair_with_amr(
            session, user, family_id=family_id, amr=family_amr
        )
        return user, access, refresh

    def _decode_refresh_claims(self, refresh_token: str) -> dict[str, Any]:
        """Verify a stateless refresh JWT and return its claims.

        Args:
            refresh_token (str): The refresh JWT.

        Returns:
            dict[str, Any]: The claims, with a non-empty ``sub``.

        Raises:
            ExpiredTokenException: When the JWT is past its ``exp`` claim.
            InvalidTokenException: When the JWT does not verify, is not a
                refresh token or carries no subject.
        """
        claims = self.jwt.decode(refresh_token)
        is_refresh = (
            claims.get("refresh") is True or claims.get("typ") == REFRESH_TOKEN_TYPE
        )
        if not is_refresh:
            raise InvalidTokenException(message="not a refresh token")
        if not claims.get("sub"):
            raise InvalidTokenException(message="refresh token missing subject")
        return claims

    def _stateless_refresh_owner(self, refresh_token: str) -> UUID | None:
        """Read whose stateless refresh JWT this is.

        Args:
            refresh_token (str): The refresh JWT.

        Returns:
            UUID | None: The user id, or ``None`` when the token does not
            verify as a live refresh token — an access token names an account
            too, and must not end sessions it could not refresh.
        """
        try:
            return UUID(str(self._decode_refresh_claims(refresh_token)["sub"]))
        except (ExpiredTokenException, InvalidTokenException, ValueError):
            return None

    async def _run_session_revokers(self, user_id: UUID) -> int:
        """Ask every registered store to end the sessions of a user.

        A store that fails does not spare the ones after it: each is asked,
        each failure is logged, and the first one is raised at the end.

        Args:
            user_id (UUID): Owner whose sessions are being killed.

        Returns:
            int: The sum of what each revoker reported.

        Raises:
            Exception: The first failure, once every revoker has run.
        """
        revoked = 0
        failure: Exception | None = None
        for revoker in self.session_revokers:
            try:
                revoked += await revoker(user_id)
            except Exception as exc:
                _LOGGER.exception(
                    "session revoker %s failed; its sessions may still be open",
                    getattr(revoker, "__qualname__", type(revoker).__qualname__),
                )
                if failure is None:
                    failure = exc
        if failure is not None:
            raise failure
        return revoked

    async def revoke_refresh_token(
        self,
        session: AsyncSession,
        *,
        refresh_token: str,
        all_sessions: bool = False,
    ) -> None:
        """Revoke a refresh token (logout). Idempotent + best-effort.

        Looks the opaque token up by hash and flips ``revoked_at`` so
        it can no longer be exchanged at ``POST /auth/refresh``, even
        before its natural expiry. By default only the token's own
        **family** (the rotation lineage from one login) is revoked;
        pass ``all_sessions=True`` to log out everywhere: every active
        refresh token the user owns, plus every session held by a store in
        :attr:`session_revokers`, as in :meth:`revoke_user_sessions`.

        Without ``refresh_token_model`` there is no row to flip, so a
        stateless refresh JWT keeps working until it expires. With
        ``all_sessions=True`` the JWT is still verified, and its ``sub``
        names the account whose :attr:`session_revokers` run.

        An unknown, expired or malformed token never raises, so logout
        endpoints stay idempotent and never leak whether a token existed.

        A revoker that raises must not keep the refresh tokens alive, and
        the caller's commit does not run once this raises. So, as in
        :meth:`_revoke_reused_family`, the caller's staged writes are rolled
        back, the refresh tokens are revoked and **committed**, and only then
        does the failure travel out. The presented token still identifies the
        account afterwards: repeating the call runs the revokers again.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The
                update is flushed (the caller owns the commit), except when
                a revoker fails.
            refresh_token (str): The refresh token to revoke.
            all_sessions (bool): When ``True``, end every session of the
                user, not just this family. Defaults to ``False``.

        Raises:
            Exception: With ``all_sessions=True`` only, what the first
                failing revoker raised, after every revoker ran.
        """
        model = self.refresh_token_model
        if model is None:
            owner = (
                self._stateless_refresh_owner(refresh_token) if all_sessions else None
            )
            if owner is not None:
                await self._run_session_revokers(owner)
            return
        digest = hash_opaque_token(refresh_token)
        result = await session.execute(select(model).where(model.token_hash == digest))
        record: BaseUserRefreshTokenModel | None = result.scalar_one_or_none()
        if record is None:
            return
        if not all_sessions:
            await self._revoke_family(session, record.family_id)
            return
        user_id = record.user_id
        try:
            await self._run_session_revokers(user_id)
        except Exception:
            await self._commit_after_rollback(
                session,
                lambda own: revoke_user_refresh_tokens(own, model, user_id=user_id),
            )
            raise
        await revoke_user_refresh_tokens(session, model, user_id=user_id)

    async def revoke_user_sessions(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
    ) -> int:
        """Revoke every active session of a user, by id.

        The administrative counterpart of :meth:`revoke_refresh_token`:
        logout-everywhere for a user whose token nobody holds — the
        account an operator just reset the password of, or one being
        locked after a report. Wraps
        :func:`revoke_user_refresh_tokens` with the service's configured
        table so the caller needs no model reference of its own, then
        runs every revoker in :attr:`session_revokers` — the cookie
        sessions :func:`~tempest_fastapi_sdk.auth.make_auth_pages_router`
        opens are registered there (:meth:`add_session_revoker`), so a
        password reset, password change or e-mail change ends them too.

        Without ``refresh_token_model`` no refresh row is revoked, since
        stateless JWT refresh tokens carry no server-side row to flip;
        those keep working until they expire.

        The revokers act on their own store as they run, outside the
        database transaction: a rollback afterwards does not bring a
        revoked cookie session back. One that raises does not spare the
        others; the first failure is raised after all of them ran, with the
        refresh-token update flushed and **not** committed, so a credential
        change in the same transaction is undone together with it.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The
                update is flushed (the caller owns the commit).
            user_id (UUID): Owner whose sessions are being killed.

        Returns:
            int: How many refresh-token rows were revoked, plus what each
            revoker reported.

        Raises:
            Exception: What the first failing revoker raised.
        """
        model = self.refresh_token_model
        revoked = (
            0
            if model is None
            else await revoke_user_refresh_tokens(session, model, user_id=user_id)
        )
        return revoked + await self._run_session_revokers(user_id)

    async def revoke_user_passkeys(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
    ) -> int:
        """Delete every WebAuthn credential of a user, by id.

        The passkey counterpart of :meth:`revoke_user_sessions`. A passkey
        signs in without the password and without the second factor, so
        recovering an account has to remove the ones registered while
        somebody else held it — there is no telling them apart from the
        owner's, so all of them go. :meth:`confirm_password_reset` and
        :meth:`mfa_reset` call this by default; the authenticated
        :meth:`change_password` and :meth:`mfa_disable` do not.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The delete
                is flushed (the caller owns the commit), so a rollback
                brings the credentials back.
            user_id (UUID): Owner whose passkeys are deleted.

        Returns:
            int: How many credential rows were deleted — ``0`` without a
            ``webauthn_credential_model``.
        """
        model = self.webauthn_credential_model
        if model is None:
            return 0
        result = cast(
            "CursorResult[Any]",
            await session.execute(delete(model).where(model.user_id == user_id)),
        )
        await session.flush()
        return int(result.rowcount or 0)

    def add_session_revoker(self, revoker: Callable[[UUID], Awaitable[int]]) -> None:
        """Register a store of sessions that a logout from everywhere ends.

        A session that is not a refresh-token row — the opaque cookie of
        :class:`~tempest_fastapi_sdk.sessions.SessionAuth` — is invisible to
        the refresh table, so a password reset would leave it alive.
        :meth:`revoke_user_sessions` and :meth:`revoke_refresh_token` with
        ``all_sessions=True`` call what is registered here.
        :func:`~tempest_fastapi_sdk.auth.make_auth_pages_router` registers
        its ``session_auth.revoke_all`` here; register your own when you
        open sessions over this service some other way. Registering the
        same callable twice keeps one entry.

        Args:
            revoker (Callable[[UUID], Awaitable[int]]): Called with the
                user id; ends every session of that user and returns how
                many it ended.
        """
        if revoker not in self.session_revokers:
            self.session_revokers.append(revoker)

    async def _issue_refresh_record(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        family_id: UUID | None,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> str:
        """Persist a fresh opaque refresh-token row, return the plaintext.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user_id (UUID): Owner of the token.
            family_id (UUID | None): Rotation lineage to attach to;
                ``None`` starts a new family.
            amr (Sequence[str] | None): Methods the family was opened with,
                stored space-separated so a rotation repeats them. ``None``
                stores ``NULL``.

        Returns:
            str: The plaintext opaque token — surfaced once, never
            stored in cleartext.

        Notes:
            Asserts that ``refresh_token_model`` is configured rather than
            handling ``None``: every caller reaches this only after the
            opt-in DB-backed refresh flow is known to be enabled.
        """
        model = self.refresh_token_model
        assert model is not None
        plain, digest = generate_opaque_token(48)
        record = model(
            user_id=user_id,
            token_hash=digest,
            family_id=family_id or uuid4(),
            expires_at=utcnow()
            + timedelta(seconds=self.jwt_settings.JWT_REFRESH_TTL_SECONDS),
            amr=" ".join(amr) if amr else None,
        )
        session.add(record)
        await session.flush()
        return plain

    async def _spend_refresh_record(
        self,
        session: AsyncSession,
        token: str,
    ) -> BaseUserRefreshTokenModel:
        """Mark a refresh token used in one conditional statement.

        The rotation is one ``UPDATE ... SET used_at = now WHERE
        token_hash = :h AND used_at IS NULL AND revoked_at IS NULL AND
        expires_at > now RETURNING *``, as in :meth:`_consume_token`: two
        concurrent redemptions of the same token both issue it, and only
        one finds ``used_at`` still empty. Reading the row first and
        writing ``used_at`` afterwards — the shape this replaces — let
        both pass the read and each mint a child in the family, with no
        reuse detected.

        When no row comes back, :meth:`_lookup_refresh_record` names the
        reason and, for a token already rotated, revokes the family. A
        row it still reads as live means a concurrent redemption is in
        flight and has not committed: that is a replay too, and the family
        is revoked the same way.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The
                statement is executed but not committed.
            token (str): Plaintext opaque token.

        Returns:
            BaseUserRefreshTokenModel: The token row, with ``used_at`` set.

        Raises:
            InvalidTokenException: When the token is unknown, revoked,
                expired or already rotated — including when a concurrent
                redemption spent it first.
        """
        model = self.refresh_token_model
        assert model is not None
        now = utcnow()
        result = await session.execute(
            update(model)
            .where(
                model.token_hash == hash_opaque_token(token),
                model.used_at.is_(None),
                model.revoked_at.is_(None),
                model.expires_at > now,
            )
            .values(used_at=now)
            .returning(model)
        )
        record: BaseUserRefreshTokenModel | None = result.scalar_one_or_none()
        if record is not None:
            return record
        live = await self._lookup_refresh_record(session, token)
        await self._revoke_reused_family(session, live)
        raise InvalidTokenException(message="refresh token reuse detected")

    async def _lookup_refresh_record(
        self,
        session: AsyncSession,
        token: str,
    ) -> BaseUserRefreshTokenModel:
        """Find a refresh-token row + run validity + reuse-detection checks.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext opaque token.

        Returns:
            BaseUserRefreshTokenModel: The valid, unused, unrevoked
            token row.

        Raises:
            InvalidTokenException: When the token is unknown, revoked,
                expired, or already rotated (reuse — the family is
                revoked as a side effect before raising).

        Notes:
            Reuse of an already-rotated token is the classic stolen-token
            signal, so the whole family is revoked before raising: without
            that, an attacker holding a descendant token could keep the
            session alive indefinitely. The revocation is **committed** —
            see :meth:`_revoke_reused_family` for why a flush was not
            enough.

            Timestamps are compared as naive UTC because the two supported
            backends disagree — SQLite stores naive, Postgres returns
            timezone-aware — and normalizing lets one code path serve both.

            Asserts that ``refresh_token_model`` is configured; callers only
            get here with the opt-in refresh flow enabled.
        """
        model = self.refresh_token_model
        assert model is not None
        digest = hash_opaque_token(token)
        result = await session.execute(select(model).where(model.token_hash == digest))
        record: BaseUserRefreshTokenModel | None = result.scalar_one_or_none()
        if record is None:
            raise InvalidTokenException(message="refresh token not recognized")
        if record.revoked_at is not None:
            raise InvalidTokenException(message="refresh token revoked")
        if record.used_at is not None:
            await self._revoke_reused_family(session, record)
            raise InvalidTokenException(message="refresh token reuse detected")
        now = utcnow().replace(tzinfo=None)
        expires_at = (
            record.expires_at.replace(tzinfo=None)
            if record.expires_at.tzinfo is not None
            else record.expires_at
        )
        if expires_at < now:
            raise InvalidTokenException(message="refresh token expired")
        return record

    async def _revoke_reused_family(
        self,
        session: AsyncSession,
        record: BaseUserRefreshTokenModel,
    ) -> None:
        """Persist the revocation that a detected replay has to leave behind.

        Args:
            session (AsyncSession): The caller's session, which is about to
                be unwound by the exception this precedes.
            record (BaseUserRefreshTokenModel): The replayed token row,
                read for its ``family_id`` before anything expires it.

        The caller raises immediately after this returns, so a flush is not
        enough: in a FastAPI request the exception travels out through the
        session dependency's teardown, the unit of work is rolled back, and
        the revocation goes with it. Measured on the issue's repro — the
        replay was refused with 401 and ``revoked: 0`` of two rows, so every
        descendant token kept refreshing. Detection without consequence is
        the worst of the three outcomes: it looks like the theft was handled.

        The order here is the whole design:

        1. ``family_id`` is read **first**, because the rollback below
           expires the instance and reading an expired column in async
           context raises ``MissingGreenlet`` rather than reloading.
        2. ``rollback()`` drops whatever else the request had staged. Those
           writes were already doomed — the request is about to fail — and
           committing them as a side effect of a security decision would be
           a surprise nobody asked for.
        3. Only then the ``UPDATE``, and a ``commit`` that outlives the
           unwind.

        The caller's session is reused when it can be: see
        :meth:`_commit_after_rollback`.
        """
        family_id = record.family_id
        await self._commit_after_rollback(
            session, lambda own: self._revoke_family(own, family_id)
        )

    async def _commit_after_rollback(
        self,
        session: AsyncSession,
        revoke: Callable[[AsyncSession], Awaitable[object]],
    ) -> None:
        """Drop what the caller staged, then revoke and commit.

        The caller's session is tried first: on SQLite a second connection
        cannot commit while another holds a transaction open. Inside
        ``async with session.begin()`` that session accepts no statement
        after a rollback, and refusing there would leave the stolen token's
        family alive. By then the rollback has released the caller's
        transaction, so a session of its own can write.

        Args:
            session (AsyncSession): The caller's session.
            revoke (Callable[[AsyncSession], Awaitable[object]]): The writes,
                given the session to run them on.
        """
        await session.rollback()
        try:
            await revoke(session)
            await session.commit()
        except InvalidRequestError:
            bind = getattr(session, "bind", None) or AsyncEngine(
                session.get_bind(self.refresh_token_model).engine
            )
            async with AsyncSession(bind) as own:
                await revoke(own)
                await own.commit()

    async def _revoke_family(
        self,
        session: AsyncSession,
        family_id: UUID,
    ) -> None:
        """Flip ``revoked_at`` on every still-active token in a family.

        Asserts that ``refresh_token_model`` is configured; callers only
        reach this with the opt-in refresh flow enabled.
        """
        model = self.refresh_token_model
        assert model is not None
        await session.execute(
            update(model)
            .where(model.family_id == family_id, model.revoked_at.is_(None))
            .values(revoked_at=utcnow())
        )
        await session.flush()
