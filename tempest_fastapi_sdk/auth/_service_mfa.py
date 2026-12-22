"""TOTP second factor of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, cast
from uuid import UUID

from sqlalchemy import delete, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth._service_mail import (
    CREDENTIAL_CHANGE_SPENT_PURPOSES,
)
from tempest_fastapi_sdk.auth._service_sessions import (
    AuthSessionFlows,
)
from tempest_fastapi_sdk.auth.exceptions import (
    MFAAlreadyEnrolledException,
    MFANotEnrolledException,
    MfaThrottledException,
)
from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.db.mixins import MFAMixin
from tempest_fastapi_sdk.exceptions import (
    UnauthorizedException,
    ValidationException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import (
    generate_opaque_token,
    hash_opaque_token,
)
from tempest_fastapi_sdk.utils.token_types import (
    AMR_CLAIM,
    AMR_OTP,
    MFA_TOKEN_TYPE,
    PASSWORD_AMR,
    token_amr,
)

if TYPE_CHECKING:
    from collections.abc import (
        Sequence,
    )
    from typing import Any

    from sqlalchemy import CursorResult

    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_recovery_code_model import (
        BaseUserRecoveryCodeModel,
    )
    from tempest_fastapi_sdk.utils.throttle import AttemptThrottle


class AuthMFAFlows(AuthSessionFlows):
    """TOTP second factor of :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    def is_mfa_enrolled(self, user: BaseUserModel) -> bool:
        """Return ``True`` when ``user`` has finished MFA enrollment.

        Checks both ``totp_enabled_at`` and the global kill-switch
        :attr:`AuthSettings.AUTH_MFA_ENABLED` — when the kill-switch
        is off, every user is treated as unenrolled so the login
        flow stays single-step.

        Args:
            user (BaseUserModel): The user to inspect.

        Returns:
            bool: Whether the condition holds for that user.
        """
        if not self.auth_settings.AUTH_MFA_ENABLED:
            return False
        return isinstance(user, MFAMixin) and user.totp_enabled_at is not None

    def issue_mfa_token(
        self,
        user: BaseUserModel,
        *,
        amr: Sequence[str] | None = PASSWORD_AMR,
    ) -> str:
        """Mint the short-lived JWT that bridges step 1 and step 2 of login.

        The token proves the first step only. Its ``typ`` claim keeps a
        route guard from accepting it as an access token, which would let a
        caller who knows just the password skip the second factor
        entirely.

        Args:
            user (BaseUserModel): The user to inspect.
            amr (Sequence[str] | None): RFC 8176 methods the first step
                proved — :data:`~tempest_fastapi_sdk.utils.PASSWORD_AMR` after
                ``/auth/login``, ``["ext"]`` after a social login,
                ``["email"]`` after an activation or reset link. Stored as
                the token's ``amr`` claim, which :meth:`second_factor_amr`
                reads back at ``/auth/mfa/verify``. ``None`` omits it.

        Returns:
            str: The generated value.
        """
        claims: dict[str, Any] = {
            "sub": str(user.id),
            "purpose": "mfa_pending",
            "typ": MFA_TOKEN_TYPE,
        }
        if amr:
            claims[AMR_CLAIM] = list(amr)
        return self.jwt.encode(
            claims,
            ttl=timedelta(
                seconds=self.auth_settings.AUTH_MFA_TOKEN_TTL_SECONDS,
            ),
        )

    def second_factor_amr(self, mfa_token: str) -> tuple[str, ...]:
        """Return the ``amr`` of the session ``/auth/mfa/verify`` opens.

        The first-step methods recorded in ``mfa_token`` by
        :meth:`issue_mfa_token`, followed by ``otp`` — so a password login
        becomes :data:`~tempest_fastapi_sdk.utils.MFA_AMR` (``["pwd", "otp"]``), a
        social login ``["ext", "otp"]`` and an emailed link
        ``["email", "otp"]``. Each value names a method that actually ran,
        which is what RFC 8176 asks of the claim. A token minted without
        the claim (by an ``issue_mfa_token`` override written before it
        existed) falls back to ``["pwd"]`` as the first step, the
        behavior of every release before this one.

        Call it only after :meth:`mfa_verify` accepted the token: it
        decodes without re-checking the purpose.

        Args:
            mfa_token (str): The token :meth:`mfa_verify` just accepted.

        Returns:
            tuple[str, ...]: The methods to stamp on the new pair.
        """
        first = token_amr(self.jwt.decode(mfa_token)) or PASSWORD_AMR
        return (*(method for method in first if method != AMR_OTP), AMR_OTP)

    async def mfa_enroll(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        recovery_code_model: type[BaseUserRecoveryCodeModel],
    ) -> tuple[str, str, list[str]]:
        """Issue a fresh TOTP secret + recovery codes for ``user``.

        ``totp_enabled_at`` is **NOT** set yet; the caller MUST
        confirm a valid code via :meth:`mfa_confirm` before MFA is
        actually active. Until then, the persisted secret is dead
        weight and login keeps working without the TOTP step.

        Refused once MFA is active (``totp_enabled_at`` set): enrolling
        wipes the recovery codes, so allowing it over an active factor
        would let a bare access token switch MFA off without the
        password and code that :meth:`mfa_disable` requires. Rotation
        is :meth:`mfa_disable` followed by a new enroll and confirm.
        Calling it again while the previous enrollment is still
        pending (never confirmed) is allowed and replaces the staged
        secret and codes. The check reads the column, not
        :meth:`is_mfa_enrolled`, so it holds even with the
        ``AUTH_MFA_ENABLED`` kill-switch off.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The user enrolling.
            recovery_code_model (type[BaseUserRecoveryCodeModel]): The
                project's concrete subclass of
                :class:`BaseUserRecoveryCodeModel`.

        Returns:
            tuple[str, str, list[str]]: ``(secret, provisioning_uri,
            recovery_codes_plaintext)`` — show all three to the user
            EXACTLY ONCE. The SDK persists only the hash of each
            recovery code.

        Raises:
            MFAAlreadyEnrolledException: When MFA is already active for
                ``user`` (409, code ``MFA_ALREADY_ENROLLED``).
            TypeError: When ``user`` does not compose
                :class:`~tempest_fastapi_sdk.db.MFAMixin`, so there is no
                column to stage the secret in. Raised before any write.
            ImportError: When the ``[mfa]`` extra is not installed.

        Notes:
            Enrolling over a pending enrollment wipes the recovery codes
            it staged, so an old code set never stays valid alongside a
            new one.
        """
        from tempest_fastapi_sdk.utils.totp import TOTPHelper

        if not isinstance(user, MFAMixin):
            raise TypeError(
                f"{type(user).__name__} has no MFA columns; compose MFAMixin "
                "into the user model (`class UserModel(MFAMixin, "
                "BaseUserModel)`) and migrate before enrolling MFA."
            )
        if user.totp_enabled_at is not None:
            raise MFAAlreadyEnrolledException()
        totp = TOTPHelper(issuer=self.auth_settings.AUTH_MFA_ISSUER)
        secret = totp.generate_secret()
        provisioning = totp.provisioning_uri(secret, user.email)
        await session.execute(
            delete(recovery_code_model).where(
                recovery_code_model.user_id == user.id,
            ),
        )
        plaintexts: list[str] = []
        for _ in range(self.auth_settings.AUTH_MFA_RECOVERY_CODES_COUNT):
            plaintext, code_hash = generate_opaque_token(8)
            plaintexts.append(plaintext)
            record = recovery_code_model(
                user_id=user.id,
                code_hash=code_hash,
            )
            session.add(record)
        attached = await self._attach(session, user)
        attached.totp_secret = secret
        attached.totp_last_step = None
        await session.flush()
        await session.refresh(attached)
        return secret, provisioning, plaintexts

    async def mfa_confirm(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        code: str,
        revoke_sessions: bool = True,
        throttle: AttemptThrottle | None = None,
    ) -> None:
        """Mark MFA as active after the user proves they can read the QR.

        Turning MFA on is the moment a user suspects someone else has the
        password, so by default every refresh token the user holds is
        revoked in the same transaction (:meth:`revoke_user_sessions`): a
        session opened with the password alone, before the factor existed,
        does not get to keep refreshing past it. Access tokens already
        issued live until their short TTL ends, and carry ``amr ==
        ["pwd"]``, so :func:`~tempest_fastapi_sdk.api.make_mfa_required_dependency`
        refuses them meanwhile. The bundled ``/auth/mfa/confirm`` route then
        issues the caller a fresh pair with
        :data:`~tempest_fastapi_sdk.utils.MFA_AMR`, so the device that confirmed
        stays signed in.

        Stateless refresh tokens (no ``refresh_token_model``) have no row to
        revoke and keep working until they expire — but they carry the
        ``amr`` of the login that minted them, so they never mint an MFA
        token either.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The user finishing enrollment.
            code (str): 6-digit code from the Authenticator app.
            revoke_sessions (bool): Revoke every refresh token of the user
                (default). ``False`` is the explicit opt-out, for a caller
                that ends the sessions some other way; the tokens it keeps
                still refresh with the ``amr`` they were born with, never
                with ``"otp"``.
            throttle (AttemptThrottle | None): Failure budget for the
                code, keyed on ``f"mfa:{user_id}"`` like
                :meth:`mfa_verify`, so the routes that check a TOTP code
                share one budget per account. ``None`` (default) leaves the
                call unthrottled — the bundled router passes its
                ``mfa_throttle``.

        Raises:
            MFAAlreadyEnrolledException: When MFA is already active for
                ``user`` (409, code ``MFA_ALREADY_ENROLLED``). Checked
                before the code, so an active factor is neither re-confirmed
                nor probed through this method, and no budget is spent.
            UnauthorizedException: When the code does not match the
                pending secret, or when its step was already spent
                (no MFA enrollment happens either way).
            ValidationException: When no secret is staged (caller
                must run :meth:`mfa_enroll` first).
            MfaThrottledException: When ``throttle`` has the account's
                attempt budget spent. Raised before the code is checked.

        Notes:
            The accepted step is stored in ``totp_last_step``, so the
            code that proves the QR was read cannot be spent again at
            ``/auth/mfa/verify`` — the first login needs a later step.
        """
        if isinstance(user, MFAMixin) and user.totp_enabled_at is not None:
            raise MFAAlreadyEnrolledException()
        if not isinstance(user, MFAMixin) or not user.totp_secret:
            raise ValidationException(
                message="MFA not initialized — call enroll first",
            )
        attached = await self._attach(session, user)
        throttle_key = f"mfa:{attached.id}"
        if throttle is not None:
            attempt = await throttle.hit(throttle_key)
            if attempt.attempts > throttle.max_attempts:
                raise MfaThrottledException(
                    message="too many invalid MFA codes, try again later",
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        if not await self._claim_totp_step(session, attached, code):
            raise UnauthorizedException(message="invalid MFA code")
        if throttle is not None:
            await throttle.reset(throttle_key)
        attached.totp_enabled_at = utcnow()
        await session.flush()
        if revoke_sessions:
            await self.revoke_user_sessions(session, user_id=attached.id)
        await session.refresh(attached)

    async def reauthenticate(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        current_password: str,
        code: str | None = None,
        recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
        throttle: AttemptThrottle | None = None,
    ) -> BaseUserModel:
        """Demand fresh proof of the account's factors before a sensitive change.

        A bearer access token proves that *someone* holds a session, not
        that the account owner is at the keyboard: a token read from a
        log, a shared device or a script injected into the page carries
        the same authority. Operations that add a lasting way into the
        account — registering a passkey is the one the bundled router
        guards with this — must not be reachable with the token alone,
        or a short-lived leak becomes a credential that outlives the
        token, a password reset and a later TOTP enrollment.

        The password is checked first, against the stored hash, as
        :meth:`change_password` does. When the account has TOTP enrolled
        (:meth:`is_mfa_enrolled`) the second factor is required too and is
        spent like at login: a TOTP step is recorded, a recovery code is
        stamped ``used_at``. An account without MFA is asked for the
        password only, and ``code`` is ignored.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The caller
                owns the commit.
            user (BaseUserModel): The authenticated account.
            current_password (str): The account's plaintext password.
            code (str | None): A 6-digit TOTP code or a recovery code;
                required when the account has MFA enrolled.
            recovery_code_model (type[BaseUserRecoveryCodeModel] | None):
                The project's concrete recovery-code model. ``None``
                (default) accepts TOTP codes only.
            throttle (AttemptThrottle | None): Failure budget for the
                second factor, keyed on ``f"mfa:{user_id}"`` like
                :meth:`mfa_verify`. ``None`` (default) leaves the factor
                check unthrottled.

        Returns:
            BaseUserModel: The account, attached to ``session``.

        Raises:
            UnauthorizedException: When the password does not match, or
                when MFA is enrolled and ``code`` is missing or matches
                neither an unspent TOTP step nor an unused recovery code.
            MfaThrottledException: When ``throttle`` has the account's
                attempt budget spent. Raised before the code is checked.
        """
        if not await self.passwords.verify_async(
            current_password, user.hashed_password
        ):
            raise UnauthorizedException(message="current password is incorrect")
        user = await self._attach(session, user)
        if not self.is_mfa_enrolled(user):
            return user
        if code is None:
            raise UnauthorizedException(message="invalid MFA code")
        throttle_key = f"mfa:{user.id}"
        if throttle is not None:
            attempt = await throttle.hit(throttle_key)
            if attempt.attempts > throttle.max_attempts:
                raise MfaThrottledException(
                    message="too many invalid MFA codes, try again later",
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        if recovery_code_model is None:
            accepted = await self._claim_totp_step(session, user, code)
        else:
            accepted = await self._verify_mfa_code(
                session, user, code, recovery_code_model
            )
        if not accepted:
            raise UnauthorizedException(message="invalid MFA code")
        if throttle is not None:
            await throttle.reset(throttle_key)
        return user

    async def mfa_disable(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        password: str,
        code: str,
        recovery_code_model: type[BaseUserRecoveryCodeModel],
        throttle: AttemptThrottle | None = None,
    ) -> None:
        """Disable MFA — requires password + active TOTP/recovery code.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The user disabling MFA.
            password (str): Plaintext password — re-verified.
            code (str): Active TOTP or single-use recovery code. A TOTP
                code whose step was already accepted (by
                :meth:`mfa_confirm`, :meth:`mfa_verify` or an earlier
                call) is refused like a wrong one.
            recovery_code_model (type[BaseUserRecoveryCodeModel]): The
                project's concrete recovery-code model — needed
                because disabling MFA wipes every code.
            throttle (AttemptThrottle | None): Failure budget for the
                code, keyed on ``f"mfa:{user_id}"`` like
                :meth:`mfa_verify`, and spent only once the password
                matched. ``None`` (default) leaves the call unthrottled —
                the bundled router passes its ``mfa_throttle``.

        Raises:
            UnauthorizedException: On wrong password OR invalid
                code.
            ValidationException: When MFA is not active in the
                first place.
            MfaThrottledException: When ``throttle`` has the account's
                attempt budget spent. Raised before the code is checked.
        """
        if not await self.passwords.verify_async(password, user.hashed_password):
            raise UnauthorizedException(message="invalid password")
        if (
            not isinstance(user, MFAMixin)
            or not user.totp_secret
            or not user.totp_enabled_at
        ):
            raise ValidationException(message="MFA not active")
        throttle_key = f"mfa:{user.id}"
        if throttle is not None:
            attempt = await throttle.hit(throttle_key)
            if attempt.attempts > throttle.max_attempts:
                raise MfaThrottledException(
                    message="too many invalid MFA codes, try again later",
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        if not await self._verify_mfa_code(session, user, code, recovery_code_model):
            raise UnauthorizedException(message="invalid MFA code")
        if throttle is not None:
            await throttle.reset(throttle_key)
        await self.mfa_reset(
            session,
            user=user,
            recovery_code_model=recovery_code_model,
            revoke_sessions=False,
            revoke_passkeys=False,
        )

    async def mfa_reset(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        recovery_code_model: type[BaseUserRecoveryCodeModel],
        revoke_sessions: bool = True,
        revoke_passkeys: bool = True,
    ) -> int:
        """Switch MFA off for ``user`` without proof of the factor.

        The operator's recovery path for an account whose owner lost both
        the authenticator and the recovery codes: :meth:`mfa_disable` cannot
        help them, because it asks for exactly what they lost. Nothing here
        is verified — no password, no code — so it belongs behind an
        operator boundary (``tempest user mfa-reset``, an admin action),
        never on a route the account holder reaches. The caller owns the
        commit and should record an audit event in the same transaction.

        The secret, ``totp_enabled_at`` and ``totp_last_step`` are cleared
        and every recovery code of the user is deleted, exactly as
        :meth:`mfa_disable` does after its checks. The check for an active
        factor reads the column, not :meth:`is_mfa_enrolled`, so it holds
        with the ``AUTH_MFA_ENABLED`` kill-switch off.

        Being account recovery, it also deletes every passkey of the user by
        default (:meth:`revoke_user_passkeys`), as
        :meth:`confirm_password_reset` does: a passkey registered by
        whoever held the lost device would otherwise keep signing in.
        :meth:`mfa_disable`, where the owner proves password and code, keeps
        both the sessions and the passkeys.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The changes
                are flushed, not committed.
            user (BaseUserModel): The user whose second factor is removed.
            recovery_code_model (type[BaseUserRecoveryCodeModel]): The
                project's concrete recovery-code model, whose rows for
                ``user`` are deleted.
            revoke_sessions (bool): Revoke every refresh token of the user
                through :meth:`revoke_user_sessions` (default): whoever holds
                the lost device may hold a live session too. ``False`` is
                the explicit opt-out.
            revoke_passkeys (bool): Delete every WebAuthn credential of the
                user (default). ``False`` is the explicit opt-out. Without a
                ``webauthn_credential_model`` there is nothing to delete.

        Returns:
            int: How many refresh-token rows were revoked — ``0`` with
            ``revoke_sessions=False`` or without a ``refresh_token_model``.

        Raises:
            ValidationException: When MFA is not active for ``user``.
        """
        if (
            not isinstance(user, MFAMixin)
            or not user.totp_secret
            or not user.totp_enabled_at
        ):
            raise ValidationException(message="MFA not active")
        attached = await self._attach(session, user)
        attached.totp_secret = None
        attached.totp_enabled_at = None
        attached.totp_last_step = None
        await session.execute(
            delete(recovery_code_model).where(
                recovery_code_model.user_id == attached.id,
            ),
        )
        await session.flush()
        await self._spend_recovery_links(
            session, user_id=attached.id, purposes=CREDENTIAL_CHANGE_SPENT_PURPOSES
        )
        if revoke_passkeys:
            await self.revoke_user_passkeys(session, user_id=attached.id)
        revoked = 0
        if revoke_sessions:
            revoked = await self.revoke_user_sessions(session, user_id=attached.id)
        await session.refresh(attached)
        return revoked

    async def mfa_verify(
        self,
        session: AsyncSession,
        *,
        mfa_token: str,
        code: str,
        recovery_code_model: type[BaseUserRecoveryCodeModel],
        throttle: AttemptThrottle | None = None,
    ) -> BaseUserModel:
        """Step 2 of two-step login — swap the intermediate token for JWTs.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            mfa_token (str): Intermediate JWT issued by step 1.
            code (str): 6-digit TOTP code OR plaintext recovery
                code from enrollment.
            recovery_code_model (type[BaseUserRecoveryCodeModel]): The
                project's concrete recovery-code model.
            throttle (AttemptThrottle | None): Failure budget keyed on
                ``f"mfa:{user_id}"`` — the account, not ``mfa_token``,
                because step 1 mints a fresh token on every login and a
                per-token key would hand the budget back to whoever
                retries ``/auth/login``. Each verification reserves one
                attempt **before** the code is checked, and the attempt
                past ``max_attempts`` is refused with ``429`` whatever the
                code; a success resets the key, so only wrong codes
                accumulate. Reserving first, rather than counting after the
                check, is what keeps a burst of concurrent guesses from all
                passing a "not blocked yet" read together. ``None``
                (default) leaves the call unthrottled — the bundled router
                always passes one.

        Returns:
            BaseUserModel: The fully authenticated user — caller
            mints the JWT pair next.

        Raises:
            UnauthorizedException: On bad / expired ``mfa_token``,
                bad code, user not enrolled in MFA, or a TOTP code
                whose step was already accepted.
            MfaThrottledException: When ``throttle`` has the
                account's attempt budget spent (``429``, carrying
                ``Retry-After``). Raised before the code is checked.

        Notes:
            A TOTP code is single-use: the accepted step is written to
            ``totp_last_step`` in one conditional ``UPDATE``, and a code
            whose step is at or below it is refused — so a code seen in
            transit is not worth a second login inside its drift window,
            even from a session that loaded the row before it was spent.
            Recovery codes were already single-use (``used_at``).
        """
        try:
            payload = self.jwt.decode(mfa_token)
        except Exception as exc:
            raise UnauthorizedException(message="invalid MFA token") from exc
        if payload.get("purpose") != "mfa_pending":
            raise UnauthorizedException(message="invalid MFA token")
        try:
            user_id = UUID(payload["sub"])
        except (KeyError, ValueError) as exc:
            raise UnauthorizedException(message="invalid MFA token") from exc
        user: BaseUserModel | None = await session.get(self.user_model, user_id)
        if user is None or not account_is_live(user):
            raise UnauthorizedException(message="invalid MFA token")
        if not self.is_mfa_enrolled(user):
            raise UnauthorizedException(message="MFA not enrolled")
        throttle_key = f"mfa:{user_id}"
        if throttle is not None:
            attempt = await throttle.hit(throttle_key)
            if attempt.attempts > throttle.max_attempts:
                raise MfaThrottledException(
                    message="too many invalid MFA codes, try again later",
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        if not await self._verify_mfa_code(session, user, code, recovery_code_model):
            raise UnauthorizedException(message="invalid MFA code")
        if throttle is not None:
            await throttle.reset(throttle_key)
        user.last_login_at = utcnow()
        await session.flush()
        await session.refresh(user)
        return user

    async def change_password_with_mfa(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        code: str,
        new_password: str,
        recovery_code_model: type[BaseUserRecoveryCodeModel] | None = None,
        revoke_sessions: bool = True,
        throttle: AttemptThrottle | None = None,
    ) -> BaseUserModel:
        """Replace the password of an MFA account on proof of the second factor.

        The path for the account whose reset e-mail cannot be reached (or
        must not be trusted) while its owner still holds the authenticator
        app or a recovery code: the factor is the proof, in place of the
        current password :meth:`change_password` asks for and of the link
        :meth:`confirm_password_reset` consumes.

        The checks run cheapest-first and the factor is spent last: the
        account must have MFA active, then the new password must pass the
        policy, and only then is ``code`` verified — so a password the
        policy refuses never burns a recovery code. ``code`` is checked by
        the same routine :meth:`mfa_verify` and :meth:`mfa_disable` use: a
        TOTP code is single-use (its step is recorded) and a recovery code
        is stamped ``used_at``.

        Unlike :meth:`mfa_verify` this is not a login: no token pair is
        minted and ``last_login_at`` is left alone. By default every refresh
        token of the user is revoked in the same transaction
        (:meth:`revoke_user_sessions`), as in :meth:`confirm_password_reset`.
        The caller owns the commit.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The account whose password is replaced.
            code (str): A 6-digit TOTP code, or one of the plaintext
                recovery codes handed out at enrollment.
            new_password (str): Plaintext replacement password.
            recovery_code_model (type[BaseUserRecoveryCodeModel] | None):
                The project's concrete recovery-code model. ``None``
                (default) accepts TOTP codes only — a recovery code then
                reads as a wrong code.
            revoke_sessions (bool): Revoke every refresh token of the user
                (default). ``False`` is the explicit opt-out, for a caller
                that ends the sessions some other way.
            throttle (AttemptThrottle | None): Failure budget, keyed on
                ``f"mfa:{user_id}"`` — the same key :meth:`mfa_verify`
                uses, so guesses here and at the login step draw on one
                budget. Reserved before the code is checked and reset on
                success. ``None`` (default) leaves the call unthrottled.

        Returns:
            BaseUserModel: The user whose password was rotated.

        Raises:
            MFANotEnrolledException: When the account has no active
                second factor (or the ``AUTH_MFA_ENABLED`` kill-switch is
                off); nothing is spent.
            ValidationException: When ``new_password`` breaks the policy;
                the code is not checked, so it is not spent.
            MfaThrottledException: When ``throttle`` has the account's
                attempt budget spent. Raised before the code is checked.
            UnauthorizedException: When ``code`` matches neither an unspent
                TOTP step nor an unused recovery code.
        """
        if not self.is_mfa_enrolled(user):
            raise MFANotEnrolledException()
        self._enforce_password_policy(new_password)
        user = await self._attach(session, user)
        throttle_key = f"mfa:{user.id}"
        if throttle is not None:
            attempt = await throttle.hit(throttle_key)
            if attempt.attempts > throttle.max_attempts:
                raise MfaThrottledException(
                    message="too many invalid MFA codes, try again later",
                    retry_after_seconds=attempt.retry_after_seconds,
                )
        if recovery_code_model is None:
            accepted = await self._claim_totp_step(session, user, code)
        else:
            accepted = await self._verify_mfa_code(
                session, user, code, recovery_code_model
            )
        if not accepted:
            raise UnauthorizedException(message="invalid MFA code")
        if throttle is not None:
            await throttle.reset(throttle_key)
        user.hashed_password = await self.passwords.hash_async(new_password)
        await session.flush()
        await self._spend_recovery_links(
            session, user_id=user.id, purposes=CREDENTIAL_CHANGE_SPENT_PURPOSES
        )
        if revoke_sessions:
            await self.revoke_user_sessions(session, user_id=user.id)
        await session.refresh(user)
        return user

    async def _claim_totp_step(
        self,
        session: AsyncSession,
        user: BaseUserModel,
        code: str,
    ) -> bool:
        """Accept ``code`` as a TOTP code at most once.

        Resolves the step ``code`` belongs to and records it in
        ``totp_last_step`` with a single conditional ``UPDATE`` that only
        matches while the stored step is ``NULL`` or older. The row count
        is the verdict: a replayed code (same step) or an older one
        matches nothing, and the decision is taken by the stored row
        rather than by the loaded object, so a session holding a stale
        copy cannot accept a step another session already spent.

        Args:
            session (AsyncSession): The active DB session. The statement
                is executed but not committed — the caller owns the
                transaction.
            user (BaseUserModel): The user whose secret is checked.
            code (str): The submitted 6-digit code.

        Returns:
            bool: ``True`` when ``code`` matched a step inside the
            configured window that had not been accepted before — and
            that step is now recorded. ``False`` when there is no secret,
            no step matches, or the step was already spent.
        """
        from tempest_fastapi_sdk.utils.totp import TOTPHelper

        model = self.user_model
        if not isinstance(user, MFAMixin) or not issubclass(model, MFAMixin):
            return False
        secret = user.totp_secret
        if not secret:
            return False
        step = TOTPHelper(issuer=self.auth_settings.AUTH_MFA_ISSUER).matching_step(
            secret,
            code,
            window=self.auth_settings.AUTH_MFA_VERIFY_WINDOW,
        )
        if step is None:
            return False
        result = cast(
            "CursorResult[Any]",
            await session.execute(
                update(model)
                .where(
                    model.id == user.id,
                    or_(
                        model.totp_last_step.is_(None),
                        model.totp_last_step < step,
                    ),
                )
                .values(totp_last_step=step)
            ),
        )
        return int(result.rowcount or 0) == 1

    async def _verify_mfa_code(
        self,
        session: AsyncSession,
        user: BaseUserModel,
        code: str,
        recovery_code_model: type[BaseUserRecoveryCodeModel],
    ) -> bool:
        """Check ``code`` against TOTP first, then unused recovery codes.

        Both branches spend what they accept: the TOTP branch records the
        step through :meth:`_claim_totp_step`, so the same code is refused
        on the next call, and the recovery-code branch stamps ``used_at``
        on the single-use code handed out (in plaintext) at enrollment.
        The stamp is one conditional ``UPDATE ... WHERE used_at IS NULL``
        and its row count is the verdict, so two sessions that both see
        the code unused before either commits accept it once: the second
        ``UPDATE`` waits for the first transaction and then matches no row.

        Args:
            session (AsyncSession): The active DB session.
            user (BaseUserModel): The user being verified.
            code (str): The submitted TOTP or recovery code.
            recovery_code_model (type[BaseUserRecoveryCodeModel]): The model
                holding this project's recovery codes.

        Returns:
            bool: ``True`` when the code matched a TOTP step not accepted
            before or an unused recovery code.
        """
        if await self._claim_totp_step(session, user, code):
            return True
        digest = hash_opaque_token(code.strip())
        result = cast(
            "CursorResult[Any]",
            await session.execute(
                update(recovery_code_model)
                .where(
                    recovery_code_model.user_id == user.id,
                    recovery_code_model.code_hash == digest,
                    recovery_code_model.used_at.is_(None),
                )
                .values(used_at=utcnow())
            ),
        )
        return int(result.rowcount or 0) == 1
