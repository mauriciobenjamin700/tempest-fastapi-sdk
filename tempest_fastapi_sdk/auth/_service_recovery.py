"""Password reset, password change and email change, verification and recovery of
:class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from tempest_fastapi_sdk.auth._service_mail import (
    CREDENTIAL_CHANGE_SPENT_PURPOSES,
    EMAIL_CHANGE_SPENT_PURPOSES,
)
from tempest_fastapi_sdk.auth._service_oauth import (
    AuthOAuthFlows,
)
from tempest_fastapi_sdk.auth.schemas import (
    EmailChangeToken,
    EmailVerificationToken,
    PasswordResetToken,
)
from tempest_fastapi_sdk.db.user_token_model import (
    UserTokenPurposeEnum,
)
from tempest_fastapi_sdk.exceptions import (
    TooManyRequestsException,
    UnauthorizedException,
    ValidationException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.throttle import login_throttle_key

if TYPE_CHECKING:
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_recovery_code_model import (
        BaseUserRecoveryCodeModel,
    )
    from tempest_fastapi_sdk.utils.throttle import AttemptThrottle


class AuthRecoveryFlows(AuthOAuthFlows):
    """Password reset, password change and email change, verification and recovery of
    :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    async def request_password_reset(
        self,
        session: AsyncSession,
        *,
        email: str,
    ) -> PasswordResetToken | None:
        """Mint a one-shot reset token for ``email``.

        Returns ``None`` when no user matches — callers should
        still respond ``202`` to avoid leaking account
        existence. Sends the email (when ``EmailUtils`` is wired)
        or returns the token for inline display per the
        ``AUTH_RETURN_TOKEN_IN_RESPONSE`` flag. An account the
        ``refuses_email_link`` predicate matches is answered
        exactly like an unknown address: no token is minted, no
        mail goes out, and ``None`` comes back.

        A mail the SMTP server does not take is answered like an
        unknown address too: the
        :class:`~tempest_fastapi_sdk.exceptions.EmailDeliveryException`
        is logged at ``ERROR`` and swallowed, no token is stored (a
        previous link keeps working), and ``None`` comes back — a
        ``503`` only for registered addresses would be an enumeration
        oracle. See :meth:`_issue_token_after_mail`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Account email.

        Returns:
            PasswordResetToken | None: The token bundle when the
            caller is configured to surface the link
            (``AUTH_RETURN_TOKEN_IN_RESPONSE``), ``None`` otherwise —
            a service without ``EmailUtils`` included, which logs a
            warning instead of handing the link over.

        Raises:
            IntegrationDisabledException: When the e-mail integration is
                switched off — see :meth:`require_mail_delivery`. Raised
                before the lookup, for known and unknown addresses alike.
        """
        self.require_mail_delivery()
        normalized = email.strip().lower()
        user_result = await session.execute(
            select(self.user_model).where(
                self.user_model.email == normalized,
            )
        )
        user_obj = user_result.scalar_one_or_none()
        user: BaseUserModel | None = user_obj
        if user is None or self.email_link_refused(user):
            return None

        reset = await self._issue_token_after_mail(
            session,
            user=user,
            purpose=UserTokenPurposeEnum.PASSWORD_RESET,
            ttl_seconds=self.auth_settings.AUTH_PASSWORD_RESET_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_PASSWORD_RESET_URL_TEMPLATE,
            mail=self._maybe_send_password_reset_email,
            payload=self._mailed_address(user),
        )
        if reset is None:
            return None

        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return PasswordResetToken(
                user_id=user.id,
                token=reset[0],
                url=reset[1],
                expires_at=reset[2],
            )
        return None

    async def confirm_password_reset(
        self,
        session: AsyncSession,
        *,
        token: str,
        new_password: str,
        revoke_sessions: bool = True,
        revoke_passkeys: bool = True,
    ) -> BaseUserModel:
        """Consume a reset token and replace the user's password.

        A reset is usually run because the old password is no longer
        trusted, so by default every refresh token the user holds is
        revoked in the same transaction (:meth:`revoke_user_sessions`) —
        a session opened with the password alone does not survive the
        rotation, exactly as in :meth:`mfa_confirm`. Access tokens
        already issued live until their short TTL ends. The bundled
        ``/auth/password-reset/confirm`` route keeps that default; the
        hash is written and the sessions are killed together, so a
        failure on either side rolls both back.

        Stateless refresh tokens (no ``refresh_token_model``) have no row
        to revoke and keep working until they expire.

        A reset is account recovery, so every passkey of the user is
        removed too (:meth:`revoke_user_passkeys`): a passkey signs in
        without the password, and one registered by whoever held the
        account would otherwise outlive the recovery. The owner's own
        passkeys go with it and are registered again after the reset. The
        authenticated :meth:`change_password` keeps them — its caller just
        proved the current password.

        ``email_verified_at`` is stamped when the link proved the mailbox of
        the current address — see :meth:`_record_email_proof`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token from the reset URL.
            new_password (str): Plaintext replacement password.
            revoke_sessions (bool): Revoke every refresh token of the user
                (default). ``False`` is the explicit opt-out, for a caller
                that ends the sessions some other way.
            revoke_passkeys (bool): Delete every WebAuthn credential of the
                user (default). ``False`` is the explicit opt-out. Without a
                ``webauthn_credential_model`` there is nothing to delete.

        Returns:
            BaseUserModel: The user whose password was rotated.

        Raises:
            ValidationException: When the new password breaks the policy.
            InvalidTokenException: On bad / expired / spent tokens, and
                when the token points to a user that no longer exists —
                for the caller that is a link that does not work, as in
                :meth:`activate` and :meth:`confirm_email_change`.
            ForbiddenException: ``exceptions.email_link_forbidden`` —
                ``403`` — when the ``refuses_email_link`` predicate
                matches the account. The token is spent and the spend is
                committed, so the link cannot be retried; the password
                hash is left untouched.
        """
        self._enforce_password_policy(new_password)
        record = await self._consume_token(
            session,
            token=token,
            purpose=UserTokenPurposeEnum.PASSWORD_RESET,
        )
        user: BaseUserModel | None = await session.get(self.user_model, record.user_id)
        if user is None:
            raise self.exceptions.invalid_token(
                message="token references a missing user"
            )
        if self.email_link_refused(user):
            await self._refuse_email_link(session)
        user.hashed_password = await self.passwords.hash_async(new_password)
        self._record_email_proof(user, record)
        await session.flush()
        await self._spend_recovery_links(
            session, user_id=user.id, purposes=CREDENTIAL_CHANGE_SPENT_PURPOSES
        )
        if revoke_passkeys:
            await self.revoke_user_passkeys(session, user_id=user.id)
        if revoke_sessions:
            await self.revoke_user_sessions(session, user_id=user.id)
        await session.refresh(user)
        return user

    async def change_password(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        current_password: str,
        new_password: str,
        revoke_sessions: bool = True,
    ) -> BaseUserModel:
        """Replace an authenticated user's password after re-auth.

        The "change my own password while logged in" flow: the caller is
        already authenticated (the router resolves ``user`` from the
        bearer token), and must prove ownership by supplying their
        ``current_password`` before the new one is accepted. No token is
        involved — this is distinct from the email-driven reset flow
        (:meth:`request_password_reset` / :meth:`confirm_password_reset`).

        A password is changed because the old one may be known to someone
        else, so by default every session of the user is revoked in the
        same transaction (:meth:`revoke_user_sessions`), as in
        :meth:`confirm_password_reset`: a refresh token minted before the
        change no longer rotates. That includes the caller's own refresh
        token; the bundled ``POST /auth/password-change`` issues the caller
        a fresh pair after this returns, in the same transaction.

        Passkeys are kept: the caller is authenticated and just proved the
        current password, so this is not account recovery. Only the
        recovery flows (:meth:`confirm_password_reset`, :meth:`mfa_reset`)
        run :meth:`revoke_user_passkeys`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The authenticated user (already loaded
                from the JWT subject).
            current_password (str): The user's current plaintext password,
                re-entered for confirmation.
            new_password (str): The plaintext replacement password.
            revoke_sessions (bool): Revoke every session of the user
                (default). ``False`` is the explicit opt-out, for a caller
                that ends the sessions some other way.

        Returns:
            BaseUserModel: The user whose password was rotated.

        Raises:
            UnauthorizedException: When ``current_password`` does not match
                the stored hash.
            ValidationException: When ``new_password`` violates the
                configured password policy.
        """
        if not await self.passwords.verify_async(
            current_password, user.hashed_password
        ):
            raise UnauthorizedException(message="current password is incorrect")
        self._enforce_password_policy(new_password)
        user = await self._attach(session, user)
        user.hashed_password = await self.passwords.hash_async(new_password)
        await session.flush()
        await self._spend_recovery_links(
            session, user_id=user.id, purposes=CREDENTIAL_CHANGE_SPENT_PURPOSES
        )
        if revoke_sessions:
            await self.revoke_user_sessions(session, user_id=user.id)
        await session.refresh(user)
        return user

    async def request_email_change(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        current_password: str,
        new_email: str,
    ) -> EmailChangeToken | None:
        """Stage a move to ``new_email`` for an authenticated user.

        The "change my email while logged in" flow, mirroring
        :meth:`change_password`: the caller is already authenticated
        (the router resolves ``user`` from the bearer token) and proves
        ownership with ``current_password``. A single-use ``EMAIL_CHANGE``
        token carrying the pending address in its payload is issued, and a
        confirmation link is emailed to the **new** address. The account
        email is NOT touched until :meth:`confirm_email_change` consumes
        the token.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The authenticated user.
            current_password (str): The user's current plaintext password,
                re-entered for confirmation.
            new_email (str): The address to move to — normalized to
                lowercase.

        Returns:
            EmailChangeToken | None: The token bundle when the caller is
            configured to surface the link
            (``AUTH_RETURN_TOKEN_IN_RESPONSE``), ``None`` otherwise.

        Raises:
            IntegrationDisabledException: When the e-mail integration is
                switched off — see :meth:`require_mail_delivery`.
            UnauthorizedException: When ``current_password`` is wrong.
            ValidationException: When ``new_email`` equals the current one.
            ConflictException: When ``new_email`` is already in use.
            EmailDeliveryException: When the confirmation mail could not
                be sent (``503 EMAIL_UNAVAILABLE``). The token row is
                flushed but not committed, so the caller's rollback drops
                it and a pending link from an earlier request survives.
                The caller is authenticated, so there is nothing to
                enumerate.
        """
        self.require_mail_delivery()
        if not await self.passwords.verify_async(
            current_password, user.hashed_password
        ):
            raise UnauthorizedException(message="current password is incorrect")
        normalized = new_email.strip().lower()
        if normalized == user.email:
            raise ValidationException(
                message="new email is the same as the current one",
            )
        if await self._email_taken(session, normalized, exclude_user_id=user.id):
            raise self.exceptions.email_taken(
                message="email already in use",
                details={"email": normalized},
            )
        bundle = await self._issue_token(
            session,
            user_id=user.id,
            purpose=UserTokenPurposeEnum.EMAIL_CHANGE,
            ttl_seconds=self.auth_settings.AUTH_EMAIL_CHANGE_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_EMAIL_CHANGE_URL_TEMPLATE,
            payload=normalized,
        )
        await self._maybe_send_email_change_email(user, normalized, bundle)
        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return EmailChangeToken(
                user_id=user.id,
                new_email=normalized,
                token=bundle[0],
                url=bundle[1],
                expires_at=bundle[2],
            )
        return None

    async def confirm_email_change(
        self,
        session: AsyncSession,
        *,
        token: str,
        revoke_sessions: bool = True,
    ) -> BaseUserModel:
        """Consume an ``EMAIL_CHANGE`` token and apply the pending address.

        Reads the pending new email from the token payload, re-checks it
        is still free (an address can be taken between request and
        confirm), flips ``user.email`` and — when
        ``AUTH_EMAIL_CHANGE_NOTIFY_OLD`` is on — sends a security notice
        to the previous address.

        ``email_verified_at`` follows the new address: stamped now when
        the link reached its holder only by mail to that address
        (:meth:`_links_prove_mailbox`), cleared otherwise, because the
        proof the account had belonged to the previous address. The column
        is flagged as written even when the new stamp equals the old one
        (a frozen clock, two proofs in the same instant): an equal value
        records no attribute history, and the ``before_update`` hook of
        :class:`~tempest_fastapi_sdk.db.BaseUserModel` would read the moved
        ``email`` as a change without proof and reset it to ``None``
        (#1009).

        The address is where the password reset goes, so moving it is a
        credential change: by default every session of the user is
        revoked in the same transaction (:meth:`revoke_user_sessions`), as
        in :meth:`confirm_password_reset`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token from the confirmation link.
            revoke_sessions (bool): Revoke every session of the user
                (default). ``False`` is the explicit opt-out, for a caller
                that ends the sessions some other way.

        Returns:
            BaseUserModel: The user whose email was changed.

        Raises:
            InvalidTokenException: On bad / expired / spent tokens, a
                missing payload, or a missing user.
            ConflictException: When the target email was taken meanwhile.
            IntegrationDisabledException: When
                ``AUTH_EMAIL_CHANGE_NOTIFY_OLD`` is on and the e-mail
                integration is switched off — see
                :meth:`require_mail_delivery`. Raised before the token is
                consumed, so the link keeps working once e-mail is back.
            EmailDeliveryException: When ``AUTH_EMAIL_CHANGE_NOTIFY_OLD``
                is on and the notice to the old address could not be sent
                (``503 EMAIL_UNAVAILABLE``). The new address and the token
                spend are flushed but not committed: the caller's rollback
                undoes both, so the account keeps its old address and the
                same link can be confirmed again once the server is back.
                The change is never applied without the notice the
                setting promises.
        """
        if self.auth_settings.AUTH_EMAIL_CHANGE_NOTIFY_OLD:
            self.require_mail_delivery(carries_token=False)
        record = await self._consume_token(
            session,
            token=token,
            purpose=UserTokenPurposeEnum.EMAIL_CHANGE,
        )
        new_email = (record.payload or "").strip().lower()
        if not new_email:
            raise self.exceptions.invalid_token(
                message="email-change token has no target address",
            )
        user: BaseUserModel | None = await session.get(self.user_model, record.user_id)
        if user is None:
            raise self.exceptions.invalid_token(
                message="token references a missing user"
            )
        if await self._email_taken(session, new_email, exclude_user_id=user.id):
            raise self.exceptions.email_taken(
                message="email already in use",
                details={"email": new_email},
            )
        old_email = user.email
        user.email = new_email
        user.email_verified_at = utcnow() if self._links_prove_mailbox() else None
        flag_modified(user, "email_verified_at")
        await session.flush()
        await self._spend_recovery_links(
            session, user_id=user.id, purposes=EMAIL_CHANGE_SPENT_PURPOSES
        )
        if revoke_sessions:
            await self.revoke_user_sessions(session, user_id=user.id)
        await session.refresh(user)
        await self._maybe_send_email_changed_notice(user, old_email, new_email)
        return user

    async def request_email_verification(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
    ) -> EmailVerificationToken | None:
        """Issue a re-verification token for the user's CURRENT email.

        Resends a "confirm you own this address" link to the account's
        existing email — no address change. Confirming it via
        :meth:`confirm_email_verification` marks the user active.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The user re-verifying.

        Returns:
            EmailVerificationToken | None: The token bundle when the
            caller surfaces the link (``AUTH_RETURN_TOKEN_IN_RESPONSE``),
            ``None`` otherwise.

        Raises:
            IntegrationDisabledException: When the e-mail integration is
                switched off — see :meth:`require_mail_delivery`.
            EmailDeliveryException: When the mail could not be sent
                (``503 EMAIL_UNAVAILABLE``). The token row is flushed but
                not committed, so the caller's rollback drops it. The
                caller is authenticated, so there is nothing to enumerate.
        """
        self.require_mail_delivery()
        bundle = await self._issue_token(
            session,
            user_id=user.id,
            purpose=UserTokenPurposeEnum.EMAIL_VERIFICATION,
            ttl_seconds=self.auth_settings.AUTH_EMAIL_VERIFICATION_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_EMAIL_VERIFICATION_URL_TEMPLATE,
            payload=self._mailed_address(user),
        )
        await self._maybe_send_email_verification_email(user, bundle)
        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return EmailVerificationToken(
                user_id=user.id,
                token=bundle[0],
                url=bundle[1],
                expires_at=bundle[2],
            )
        return None

    async def confirm_email_verification(
        self,
        session: AsyncSession,
        *,
        token: str,
    ) -> BaseUserModel:
        """Consume an ``EMAIL_VERIFICATION`` token and mark the user active.

        Also stamps ``email_verified_at`` when the link proved the
        mailbox of the current address — see :meth:`_record_email_proof`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token from the verification link.

        Returns:
            BaseUserModel: The verified user.

        Raises:
            InvalidTokenException: On bad / expired / spent tokens, or a
                missing user.
        """
        record = await self._consume_token(
            session,
            token=token,
            purpose=UserTokenPurposeEnum.EMAIL_VERIFICATION,
        )
        user: BaseUserModel | None = await session.get(self.user_model, record.user_id)
        if user is None:
            raise self.exceptions.invalid_token(
                message="token references a missing user"
            )
        user.is_active = True
        self._record_email_proof(user, record)
        await session.flush()
        await session.refresh(user)
        return user

    async def request_email_recovery(
        self,
        session: AsyncSession,
        *,
        email: str,
        new_email: str,
        current_password: str,
        mfa_code: str | None = None,
        recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
        login_throttle: AttemptThrottle | None = None,
        login_ip_throttle: AttemptThrottle | None = None,
        client_ip: str | None = None,
        mfa_throttle: AttemptThrottle | None = None,
    ) -> EmailChangeToken | None:
        """Start an email move for a user who lost access to their mailbox.

        The **unauthenticated** recovery entry point. The account is
        located by its current (old) ``email``; identity is proven by
        ``current_password`` and — when the account has MFA enrolled — a
        valid ``mfa_code``. On success an ``EMAIL_CHANGE`` token is issued
        and the confirmation link emailed to the NEW address; confirming
        it runs through the same :meth:`confirm_email_change` path (which
        notifies the old address).

        To avoid account enumeration this returns ``None`` (the router
        answers a generic ``202``) for every soft failure — unknown email,
        wrong password, or a missing/invalid MFA code. The only hard error
        is a target address already in use, or a deployment that enabled
        recovery without wiring ``recovery_code_model`` for an MFA user.

        The password and the second factor checked here are the same ones
        ``/auth/login`` and ``/auth/mfa/verify`` check, so they spend the
        same budgets — otherwise this route would be the way around them.
        ``login_throttle`` is reserved on
        :func:`~tempest_fastapi_sdk.utils.throttle.login_throttle_key` of
        ``email`` before the password is checked, and ``mfa_throttle`` on
        ``f"mfa:{user_id}"`` before the code is checked; ``login_ip_throttle``
        reserves one slot before anything else, so concurrent guesses
        cannot outrun it, and gives it back once the password and code both
        matched, as on ``/auth/login``. A spent
        budget answers like any other soft failure — ``None``, the generic
        ``202`` — whatever the password or code, and never issues a link.
        A matching password clears the e-mail key and a matching code the
        MFA key, as on the login doors. The bundled router passes its own
        throttles; ``None`` (default) leaves that budget unchecked.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): The account's current (old) email.
            new_email (str): The address to recover the account to.
            current_password (str): The account password, for identity
                proof.
            mfa_code (str | None): TOTP or recovery code, required when
                the account has MFA enrolled.
            recovery_code_model (type[BaseUserRecoveryCodeModel] | None):
                The project's recovery-code model, needed to verify a
                recovery-code ``mfa_code``.
            login_throttle (AttemptThrottle | None): The per-e-mail login
                budget.
            login_ip_throttle (AttemptThrottle | None): The per-IP login
                budget, keyed ``f"login-ip:{client_ip}"``. Ignored without
                ``client_ip``.
            client_ip (str | None): The caller's address, for
                ``login_ip_throttle``.
            mfa_throttle (AttemptThrottle | None): The per-account
                second-factor budget.

        Returns:
            EmailChangeToken | None: The token bundle when the caller
            surfaces the link (``AUTH_RETURN_TOKEN_IN_RESPONSE``), ``None``
            otherwise (including every soft identity-proof failure and
            every spent budget).

        Raises:
            ValidationException: When ``recovery_code_model`` is missing
                for an MFA-enrolled account, or ``new_email`` equals the
                current one.
            ConflictException: When ``new_email`` is already in use.
            IntegrationDisabledException: When the e-mail integration is
                switched off — see :meth:`require_mail_delivery`. Raised
                before the lookup, so it reveals nothing about the account.
            EmailDeliveryException: When the confirmation mail could not
                be sent (``503 EMAIL_UNAVAILABLE``). Unlike the soft
                failures this is raised, not turned into ``None``: the
                send happens only after the password (and the MFA code,
                when enrolled) matched, so the ``503`` is answered only
                to someone who already proved the account is theirs —
                the same point where a taken ``new_email`` answers
                ``409``. The token row is flushed but not committed, so
                the caller's rollback drops it.
        """
        self.require_mail_delivery()
        ip_throttle = login_ip_throttle if client_ip is not None else None
        ip_key = f"login-ip:{client_ip}"
        if ip_throttle is not None:
            try:
                await ip_throttle.reserve(ip_key)
            except TooManyRequestsException:
                return None
        email_key = login_throttle_key(email)
        if login_throttle is not None:
            attempt = await login_throttle.hit(email_key)
            if attempt.attempts > login_throttle.max_attempts:
                return None
        normalized_old = email.strip().lower()
        result = await session.execute(
            select(self.user_model).where(self.user_model.email == normalized_old),
        )
        user: BaseUserModel | None = result.scalar_one_or_none()
        if user is None or not await self.passwords.verify_async(
            current_password, user.hashed_password
        ):
            return None
        if login_throttle is not None:
            await login_throttle.reset(email_key)
        if self.is_mfa_enrolled(user):
            if not mfa_code:
                return None
            if recovery_code_model is None:
                raise ValidationException(
                    message="recovery_code_model is required to verify MFA",
                )
            mfa_key = f"mfa:{user.id}"
            if mfa_throttle is not None:
                attempt = await mfa_throttle.hit(mfa_key)
                if attempt.attempts > mfa_throttle.max_attempts:
                    return None
            if not await self._verify_mfa_code(
                session, user, mfa_code, recovery_code_model
            ):
                return None
            if mfa_throttle is not None:
                await mfa_throttle.reset(mfa_key)
        if ip_throttle is not None:
            await ip_throttle.release(ip_key)
        normalized_new = new_email.strip().lower()
        if normalized_new == user.email:
            raise ValidationException(
                message="new email is the same as the current one",
            )
        if await self._email_taken(session, normalized_new, exclude_user_id=user.id):
            raise self.exceptions.email_taken(
                message="email already in use",
                details={"email": normalized_new},
            )
        bundle = await self._issue_token(
            session,
            user_id=user.id,
            purpose=UserTokenPurposeEnum.EMAIL_CHANGE,
            ttl_seconds=self.auth_settings.AUTH_EMAIL_CHANGE_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_EMAIL_CHANGE_URL_TEMPLATE,
            payload=normalized_new,
        )
        await self._maybe_send_email_change_email(user, normalized_new, bundle)
        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return EmailChangeToken(
                user_id=user.id,
                new_email=normalized_new,
                token=bundle[0],
                url=bundle[1],
                expires_at=bundle[2],
            )
        return None
