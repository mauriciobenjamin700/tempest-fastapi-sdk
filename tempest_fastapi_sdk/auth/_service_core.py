"""Construction, shared lookups and guards of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth.exceptions import (
    AuthExceptions,
)
from tempest_fastapi_sdk.auth.guards import (
    GuardException,
    UserT,
    require_active,
    require_admin,
    require_authenticated,
)
from tempest_fastapi_sdk.db.user_token_model import (
    BaseUserTokenModel,
)
from tempest_fastapi_sdk.exceptions import (
    ForbiddenException,
    NotFoundException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.jwt import JWTUtils
from tempest_fastapi_sdk.utils.password import (
    PasswordPolicy,
    PasswordUtils,
    PasswordViolationCodeEnum,
    check_password_policy,
)

if TYPE_CHECKING:
    from collections.abc import (
        Awaitable,
        Callable,
    )
    from typing import Any, NoReturn

    from sqlalchemy import CursorResult

    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
    from tempest_fastapi_sdk.db.user_model import BaseUserModel
    from tempest_fastapi_sdk.db.user_oauth_account_model import (
        BaseUserOAuthAccountModel,
    )
    from tempest_fastapi_sdk.db.user_refresh_token_model import (
        BaseUserRefreshTokenModel,
    )
    from tempest_fastapi_sdk.db.user_webauthn_credential_model import (
        BaseWebAuthnCredentialModel,
    )
    from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
    from tempest_fastapi_sdk.utils.email import EmailUtils


_LOGGER: logging.Logger = logging.getLogger("tempest_fastapi_sdk.auth.service")
"""Where an enumeration-safe flow records the mail it could not send."""

SIGNUP_PROTECTED_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "email",
        "hashed_password",
        "is_active",
        "is_admin",
        "email_verified_at",
        "totp_secret",
        "totp_enabled_at",
        "totp_last_step",
        "last_login_at",
        "created_at",
        "updated_at",
        "deleted_at",
        "created_by",
        "updated_by",
    }
)
"""User columns ``signup(fields=...)`` refuses to set.

The service owns each of them: ``email`` is normalized and checked for
duplicates, ``hashed_password`` comes from the policy-checked password,
``is_active`` from ``AUTH_AUTO_ACTIVATE``, ``email_verified_at`` from a
confirmed mailed link, and the :class:`~tempest_fastapi_sdk.db.MFAMixin`
columns (``totp_secret``, ``totp_enabled_at``, ``totp_last_step``) from the
enrollment flow, which proves the authenticator holds the secret before the
factor turns on. ``is_admin`` and ``id`` are never something a sign-up form
decides, and neither are the bookkeeping columns the SDK models keep:
``last_login_at`` (written by login), ``created_at`` / ``updated_at`` (the
database clock), ``deleted_at`` (:class:`~tempest_fastapi_sdk.db.SoftDeleteMixin`
-- a row born deleted is refused by every SDK login and user dependency)
and ``created_by`` / ``updated_by``
(:class:`~tempest_fastapi_sdk.db.AuditMixin`, which would let a sign-up
claim another principal authored it). On top of this set, every
column the user model declares in
``__secret_columns__`` (:meth:`~tempest_fastapi_sdk.BaseModel.get_secret_columns`)
is refused too, so a credential column a project adds is covered without
editing this list. ``make_auth_router`` drops them from a ``signup_schema``
before forwarding, so a schema field named ``is_admin`` cannot reach the
row.
"""


async def revoke_user_refresh_tokens(
    session: AsyncSession,
    refresh_token_model: type[BaseUserRefreshTokenModel],
    *,
    user_id: UUID,
) -> int:
    """Revoke every still-active refresh token one user owns.

    "Log out everywhere", addressed by user id rather than by a
    presented token — the shape an administrator needs. Rotating a
    credential out of band (an operator resetting a password from the
    CLI, a support agent locking a compromised account) leaves every
    already-issued refresh token exchangeable until its natural expiry,
    which is exactly the window the reset exists to close, and
    :meth:`UserAuthService.revoke_refresh_token` cannot close it because
    it starts from a token the operator does not have.

    Rows already carrying a ``revoked_at`` are left untouched, so the
    returned count is the number of sessions this call actually killed
    and calling twice reports ``0`` the second time.

    The update is flushed, never committed — the caller owns the
    transaction, so the revocation lands or rolls back together with
    whatever else it is changing (the new password hash, typically).

    Args:
        session (AsyncSession): Active SQLAlchemy session.
        refresh_token_model (type[BaseUserRefreshTokenModel]): The
            project's concrete refresh-token table.
        user_id (UUID): Owner whose sessions are being killed.

    Returns:
        int: How many refresh-token rows were revoked.
    """
    result = cast(
        "CursorResult[Any]",
        await session.execute(
            update(refresh_token_model)
            .where(
                refresh_token_model.user_id == user_id,
                refresh_token_model.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
        ),
    )
    await session.flush()
    return int(result.rowcount or 0)


class AuthServiceCore:
    """Construction, shared lookups and guards of :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    def __init__(
        self,
        *,
        user_model: type[BaseUserModel],
        token_model: type[BaseUserTokenModel],
        auth_settings: AuthSettings,
        jwt_settings: JWTSettings,
        email: EmailUtils | None = None,
        passwords: PasswordUtils | None = None,
        jwt: JWTUtils | None = None,
        db: AsyncDatabaseManager | None = None,
        refresh_token_model: type[BaseUserRefreshTokenModel] | None = None,
        oauth_account_model: type[BaseUserOAuthAccountModel] | None = None,
        exceptions: AuthExceptions | None = None,
        refuses_email_link: Callable[[Any], bool] | None = None,
        webauthn_credential_model: type[BaseWebAuthnCredentialModel] | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            user_model (type[BaseUserModel]): Concrete user model
                — usually ``src.db.models.UserModel``.
            token_model (type[BaseUserTokenModel]): Concrete token
                model — usually ``src.db.models.UserTokenModel``.
            auth_settings (AuthSettings): The mixin populating
                activation / reset behavior.
            jwt_settings (JWTSettings): The mixin populating
                signing keys and TTLs.
            email (EmailUtils | None): Configured email helper.
                When ``None``, the service never tries to send: with
                ``ENV`` at ``development`` or ``test`` a flow carrying a
                link answers as if the mail had gone out and logs a
                warning (``AUTH_RETURN_TOKEN_IN_RESPONSE`` returns the
                link in the response instead), and in any other
                environment it answers ``503 INTEGRATION_DISABLED`` (see
                :meth:`require_mail_delivery`).
            passwords (PasswordUtils | None): Override for tests;
                defaults to a fresh instance.
            jwt (JWTUtils | None): The instance that signs and reads
                every token; defaults to one built from ``jwt_settings``.
                Pass a :class:`~tempest_fastapi_sdk.utils.DeferredJWTUtils`
                when ``JWT_SECRET_SOURCE`` is ``"database"`` and give it the
                key at startup with
                :func:`~tempest_fastapi_sdk.auth.bind_jwt_secret`.
            db (AsyncDatabaseManager | None): Optional handle for
                services that open their own sessions inside
                helpers like background tasks.
            refresh_token_model (type[BaseUserRefreshTokenModel] | None):
                Concrete refresh-token model — usually
                ``src.db.models.UserRefreshTokenModel``. **Opt-in:**
                when provided, refresh tokens become opaque,
                DB-backed, single-use values with real rotation,
                reuse detection and revocation. When ``None``
                (default), the service keeps issuing the legacy
                stateless JWT refresh token (no DB persistence, no
                revocation).
            oauth_account_model (type[BaseUserOAuthAccountModel] | None):
                Concrete linked-identity model — usually
                ``src.db.models.UserOAuthAccountModel``. **Opt-in:**
                required by :meth:`login_with_oauth` and therefore by
                the ``/auth/oauth/*`` endpoints; ``None`` (default)
                leaves social login unavailable.
            exceptions (AuthExceptions | None): The class raised at each
                refusal point — wrong credentials, inactive account,
                taken email, each password-policy violation, invalid
                single-use link. Pass your own subclasses to keep the
                ``code`` your clients already handle. ``None`` (default)
                raises the SDK's own classes.
            refuses_email_link (Callable[[Any], bool] | None): Predicate
                deciding, per account, whether the *emailed* link flows
                are closed to it — an operator or staff member whose
                mailbox must not be enough to rotate the password or
                reactivate the account. Called with the service's own
                ``user_model`` instance; ``True`` means refused, so a
                privileged account passes ``lambda user: user.is_staff``.
                The argument is ``Any`` for the same reason as
                ``on_signup``'s: callable parameters are contravariant, so
                a signature naming ``BaseUserModel`` would reject the
                predicate everyone writes (typed against their own model).
                ``None`` (default) keeps every account on the current
                behavior. See :class:`EmailLinkForbiddenException`.
            webauthn_credential_model (type[BaseWebAuthnCredentialModel] | None):
                Concrete passkey table — usually
                ``src.db.models.UserWebAuthnCredentialModel``, the one the
                project's :class:`~tempest_fastapi_sdk.auth.webauthn.WebAuthnService`
                stores into. Read by :meth:`revoke_user_passkeys`, which the
                account-recovery flows (:meth:`confirm_password_reset`,
                :meth:`mfa_reset`) run by default. ``None`` (default) means
                there are no passkeys to revoke; ``make_auth_router(webauthn=...)``
                fills it from the WebAuthn service when it is left unset.

        Raises:
            ValueError: When ``jwt`` is ``None`` and ``jwt_settings`` has no
                key to sign with, because ``JWT_SECRET_SOURCE`` is
                ``"database"`` and ``JWT_SECRET`` is not set.
        """
        if (
            jwt is None
            and jwt_settings.JWT_SECRET_SOURCE == "database"
            and not jwt_settings.JWT_SECRET.get_secret_value()
        ):
            raise ValueError(
                "JWT_SECRET_SOURCE=database and JWT_SECRET is not set: pass "
                "jwt=DeferredJWTUtils(**settings.deferred_jwt_kwargs()) and call "
                "bind_jwt_secret at startup"
            )
        self.exceptions: AuthExceptions = exceptions or AuthExceptions()
        self.user_model: type[BaseUserModel] = user_model
        self.token_model: type[BaseUserTokenModel] = token_model
        self.auth_settings: AuthSettings = auth_settings
        self.jwt_settings: JWTSettings = jwt_settings
        self.email: EmailUtils | None = email
        self.passwords: PasswordUtils = passwords or PasswordUtils()
        self.jwt: JWTUtils = jwt or JWTUtils(
            secret=jwt_settings.JWT_SECRET.get_secret_value(),
            algorithm=jwt_settings.JWT_ALGORITHM,
        )
        self.db: AsyncDatabaseManager | None = db
        self.refresh_token_model: type[BaseUserRefreshTokenModel] | None = (
            refresh_token_model
        )
        self.oauth_account_model: type[BaseUserOAuthAccountModel] | None = (
            oauth_account_model
        )
        self.refuses_email_link: Callable[[Any], bool] | None = refuses_email_link
        self.session_revokers: list[Callable[[UUID], Awaitable[int]]] = []
        self.webauthn_credential_model: type[BaseWebAuthnCredentialModel] | None = (
            webauthn_credential_model
        )

    def _links_prove_mailbox(self) -> bool:
        """Return whether this service's links reach their holder only by mail.

        Confirming a link proves control of the mailbox only when the
        mailbox was the one way to get it. Three configurations break
        that, each letting a registrant confirm an address they cannot
        read: ``AUTH_AUTO_ACTIVATE`` (active at signup, no link at all),
        ``AUTH_RETURN_TOKEN_IN_RESPONSE`` (the link comes back in the HTTP
        response), and a service built without ``EmailUtils`` (no mail goes
        out, so a link redeemed there came from the code that called the
        service). Under any of them the flows still work, but none of them
        stamps ``email_verified_at``.

        Returns:
            bool: ``True`` when a confirmed activation, verification,
            password-reset or e-mail-change link proves the holder reads the mailbox.
        """
        if self.email is None:
            return False
        if self.auth_settings.AUTH_AUTO_ACTIVATE:
            return False
        return not self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE

    def _mailed_address(self, user: BaseUserModel) -> str | None:
        """Return the token payload that binds a link to the mailbox it went to.

        Activation, password-reset and e-mail-verification tokens carry the
        address they were mailed to, and only when the link travels by mail alone
        (:meth:`_links_prove_mailbox` at issue time). A link surfaced in
        the response carries ``None``, so it can never stamp
        ``email_verified_at`` later, even if the configuration changes
        before it is confirmed.

        Args:
            user (BaseUserModel): The account the link is for.

        Returns:
            str | None: ``user.email`` for a mail-only link, else ``None``.
        """
        return user.email if self._links_prove_mailbox() else None

    def _record_email_proof(
        self, user: BaseUserModel, record: BaseUserTokenModel
    ) -> None:
        """Stamp ``email_verified_at`` when a confirmed link proved the mailbox.

        Three conditions, all required: the token was issued as a
        mail-only link (its payload is the address, see
        :meth:`_mailed_address`); that address is still the account's
        current ``email`` — an operator may have edited it between the
        mail and the click, and the click proves the old mailbox, not the
        new one; and links still travel only by mail
        (:meth:`_links_prove_mailbox` at confirm time). Otherwise the
        column is left as it was. A token issued before this check
        existed has no payload and therefore stamps nothing.

        Args:
            user (BaseUserModel): The account the link belongs to.
            record (BaseUserTokenModel): The consumed token row.
        """
        if record.payload is None or record.payload != user.email:
            return
        if not self._links_prove_mailbox():
            return
        user.email_verified_at = utcnow()

    async def _attach[UserT: BaseUserModel](
        self, session: AsyncSession, user: UserT
    ) -> UserT:
        """Return ``user`` guaranteed to belong to ``session``.

        Every method that receives an already-loaded user from its caller —
        rather than fetching it itself — is one ``session`` mismatch away from
        losing its writes. A detached (or foreign-session) instance accepts
        attribute assignment happily, ``session.flush()`` then finds nothing to
        write because the instance is not in that session's identity map, and the
        following ``session.refresh()`` raises ``InvalidRequestError: Instance is
        not persistent within this Session``. The failure mode is the worst kind:
        the write silently vanishes, and the error surfaces one line later
        pointing at ``refresh`` instead of at the real cause.

        The bundled router hands over a request-scoped, attached instance, so
        this is normally a no-op check. It matters for callers driving the
        service directly — a background task, a CLI command, a test — where the
        user may have been loaded somewhere else entirely.

        ``merge`` is used rather than a re-fetch by primary key so pending
        in-memory changes on the passed instance are carried over instead of
        being discarded.

        Args:
            session (AsyncSession): The session the write must land on.
            user (UserT): The user handed in by the caller. The type is
                carried through, so a ``user`` narrowed to
                :class:`~tempest_fastapi_sdk.db.MFAMixin` comes back narrowed.

        Returns:
            UserT: ``user`` itself when already attached, otherwise the
                session-local instance to mutate in its place.
        """
        if user in session:
            return user
        merged: UserT = await session.merge(user)
        return merged

    async def get_user(
        self,
        subject: str | UUID,
        session: AsyncSession,
    ) -> BaseUserModel:
        """Resolve a JWT subject (the user id) to the persisted user.

        Session-explicit twin of :meth:`load_user` — use it when the
        caller already owns a session (matches the rest of the
        service's API, where every method takes the ``AsyncSession``).

        Args:
            subject (str | UUID): The JWT ``sub`` claim — the user id.
            session (AsyncSession): Active SQLAlchemy session.

        Returns:
            BaseUserModel: The loaded user.

        Raises:
            NotFoundException: When the subject is malformed or no user
                with that id exists.
        """
        try:
            user_id = subject if isinstance(subject, UUID) else UUID(str(subject))
        except (ValueError, AttributeError) as exc:
            raise NotFoundException(message="User not found") from exc
        user: BaseUserModel | None = await session.get(self.user_model, user_id)
        if user is None:
            raise NotFoundException(message="User not found")
        return user

    async def load_user(self, subject: str) -> BaseUserModel:
        """Resolve a JWT subject to a user, opening the service's own session.

        This is the single-argument async callable that
        :func:`tempest_fastapi_sdk.api.make_jwt_user_dependency` expects, so
        a project can wire the authenticated-user dependency without
        hand-writing a loader:

            >>> get_current_user = auth_service.current_user_dependency()

        Requires the service to have been built with ``db=`` so it can
        open a session on its own.

        Args:
            subject (str): The JWT ``sub`` claim — the user id.

        Returns:
            BaseUserModel: The loaded user.

        Raises:
            RuntimeError: When the service was created without ``db=``.
            NotFoundException: When no user with that id exists.
        """
        if self.db is None:
            raise RuntimeError(
                "UserAuthService was created without `db=`; pass an "
                "AsyncDatabaseManager to use load_user / "
                "current_user_dependency."
            )
        async with self.db.get_session_context() as session:
            return await self.get_user(subject, session)

    def inactive_account_error(self) -> ForbiddenException:
        """Build the refusal for an account that is no longer active.

        One factory for every place the service refuses an inactive
        account it has already identified — ``login`` under
        ``AUTH_REVEAL_INACTIVE_ACCOUNT``, :meth:`refresh_tokens`,
        :meth:`current_user_dependency` and the authenticated routes of
        ``make_auth_router`` — so the
        ``code`` a client sees does not depend on which of them caught it.

        Returns:
            ForbiddenException: ``exceptions.account_inactive`` with the
            ``ACCOUNT_INACTIVE`` message key (``403`` by default).
        """
        return self.exceptions.account_inactive(
            message="account is not active",
            message_key="ACCOUNT_INACTIVE",
        )

    def require_mailer_for_login_rule(self) -> None:
        """Refuse a login rule whose way out could never be mailed.

        Called by the router factories, since the mailer is a constructor
        argument no settings check can see.

        Raises:
            RuntimeError: When ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is on
                and the service has no ``EmailUtils``.
        """
        if self.auth_settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL and self.email is None:
            raise RuntimeError(
                "AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL=True needs "
                "UserAuthService(email=...): without a mailer no unverified "
                "account could ever confirm its address and sign in."
            )

    def require_verified_login(self, user: BaseUserModel) -> None:
        """Refuse the sign-in of an account whose address was never proven.

        Does nothing unless ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is on.
        Called once the credential was accepted, by :meth:`login`,
        :meth:`refresh_tokens`, the social login and every route of
        ``make_auth_router`` that issues a token pair. A project with a
        sign-in of its own calls it at the same point.

        Args:
            user (BaseUserModel): The account that proved its credential.

        Raises:
            ForbiddenException: ``exceptions.email_not_verified`` with the
                ``EMAIL_NOT_VERIFIED`` message key (``403`` by default).
        """
        if not self.auth_settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL:
            return
        if user.email_verified_at is None:
            raise self.exceptions.email_not_verified(
                message="e-mail address is not verified",
                message_key="EMAIL_NOT_VERIFIED",
            )

    @staticmethod
    def require_authenticated(
        user: UserT | None,
        *,
        exception: GuardException | None = None,
    ) -> UserT:
        """Assert the user is authenticated; return it narrowed to non-``None``.

        Thin static mirror of
        :func:`tempest_fastapi_sdk.auth.require_authenticated` so a service
        already in scope can guard without an extra import:

            >>> user = auth_service.require_authenticated(current)

        Deliberately **narrower than the function it forwards to**: that one
        takes an unbound ``SubjectT``, because the SDK also hands out
        subjects that are not user models (a ``FirebaseIdentity``, for one).
        Reached through this service the subject is always the service's own
        ``UserT``, so keeping the bound here buys back the checking the free
        function had to give up. Guarding a provider identity calls the
        function directly.

        Args:
            user (UserT | None): The resolved request user.
            exception (GuardException | None): Factory for the refusal.
                ``None`` (default) raises
                :class:`UnauthorizedException` with the generic
                ``UNAUTHORIZED`` code.

        Returns:
            UserT: The same user, narrowed to non-``None``.

        Raises:
            AppException: When ``user`` is ``None`` — whatever
                ``exception`` builds, or :class:`UnauthorizedException`
                (HTTP 401).
        """
        return require_authenticated(user, exception=exception)

    @staticmethod
    def require_active(
        user: UserT | None,
        *,
        exception: GuardException | None = None,
        unauthenticated: GuardException | None = None,
    ) -> UserT:
        """Assert the user is authenticated and active. See :func:`require_active`.

        Args:
            user (UserT | None): The resolved request user.
            exception (GuardException | None): Factory for the refusal
                when ``is_active`` is falsy. ``None`` (default) raises
                :class:`ForbiddenException`.
            unauthenticated (GuardException | None): Factory for the
                ``user is None`` case.

        Returns:
            UserT: The authenticated, active user.

        Raises:
            AppException: When ``user`` is ``None`` (HTTP 401 by
                default) or ``user.is_active`` is falsy (HTTP 403 by
                default).
        """
        return require_active(
            user, exception=exception, unauthenticated=unauthenticated
        )

    @staticmethod
    def require_admin(
        user: UserT | None,
        *,
        exception: GuardException | None = None,
        unauthenticated: GuardException | None = None,
    ) -> UserT:
        """Assert the user is authenticated and an admin. See :func:`require_admin`.

        Args:
            user (UserT | None): The resolved request user.
            exception (GuardException | None): Factory for the refusal
                when ``is_admin`` is falsy. ``None`` (default) raises
                :class:`ForbiddenException` with the generic
                ``FORBIDDEN`` code — which is exactly what a project
                carrying its own ``USER_IS_NOT_ADMIN`` needs to replace.
            unauthenticated (GuardException | None): Factory for the
                ``user is None`` case.

        Returns:
            UserT: The authenticated admin user.

        Raises:
            AppException: When ``user`` is ``None`` (HTTP 401 by
                default) or ``user.is_admin`` is falsy (HTTP 403 by
                default).
        """
        return require_admin(user, exception=exception, unauthenticated=unauthenticated)

    def _enforce_password_policy(self, password: str) -> None:
        """Validate ``password`` against the configured policy.

        Length (``AUTH_PASSWORD_MIN_LENGTH``) is always enforced.
        When ``AUTH_PASSWORD_REQUIRE_COMPLEXITY`` is on, the effective
        length floor is raised to at least 8 (a configured value below
        8 is ignored in complexity mode) and the password must also
        contain at least one lowercase letter, one uppercase letter,
        one digit, and one special (non-alphanumeric) character.

        The upper bound (``AUTH_PASSWORD_MAX_BYTES``, default 72) is
        measured in UTF-8 **bytes**, because that is the unit bcrypt
        counts: ``bcrypt.hashpw`` raises ``ValueError`` past 72 bytes.
        Without this check that surfaced as an HTTP 500 from signup /
        password-reset / password-change, and 72 bytes is reached well
        before 72 characters on non-ASCII input (four bytes per emoji).

        Args:
            password (str): The plaintext password to check.

        The exception class comes from :attr:`exceptions` — one field
        per violation — and its ``message_key`` is the violation's
        :class:`~tempest_fastapi_sdk.utils.PasswordViolationCodeEnum`, so a message
        catalog renders "too short" and "too long" differently while the
        ``details`` stay structured.

        Raises:
            ValidationException: When the password is too short, too
                long for the hasher, or — under complexity mode —
                missing a required character class.
        """
        violation = check_password_policy(
            password,
            PasswordPolicy.from_settings(self.auth_settings),
        )
        if violation is None:
            return
        exception = {
            PasswordViolationCodeEnum.PASSWORD_TOO_SHORT: (
                self.exceptions.password_too_short
            ),
            PasswordViolationCodeEnum.PASSWORD_TOO_LONG: (
                self.exceptions.password_too_long
            ),
            PasswordViolationCodeEnum.PASSWORD_TOO_WEAK: (
                self.exceptions.password_too_weak
            ),
        }[violation.code]
        raise exception(
            message=violation.message,
            details=violation.details,
            message_key=violation.code.value,
            message_params=violation.details,
        )

    async def _email_taken(
        self,
        session: AsyncSession,
        email: str,
        *,
        exclude_user_id: UUID | None = None,
    ) -> bool:
        """Return ``True`` when ``email`` already belongs to another user.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Normalized email to check.
            exclude_user_id (UUID | None): A user id to exclude from the
                check (the user performing the change).

        Returns:
            bool: Whether a different user already holds ``email``.
        """
        stmt = select(self.user_model.id).where(self.user_model.email == email)
        if exclude_user_id is not None:
            stmt = stmt.where(self.user_model.id != exclude_user_id)
        result = await session.execute(stmt)
        return result.scalar_one_or_none() is not None

    def email_link_refused(self, user: BaseUserModel) -> bool:
        """Return whether the emailed link flows are closed for ``user``.

        The gate behind ``refuses_email_link``: :meth:`signup` (when it
        would mint the first activation link) and every request and
        confirm method that would mint or spend an activation or
        password-reset link ask here first, and so does the backend-rendered reset form
        (``AUTH_BACKEND_LINKS=True``), which only peeks the token and
        would otherwise show a form whose submit is bound to fail. The
        argument is the service's own ``user_model`` instance, which is
        what the configured predicate was written against.

        Args:
            user (BaseUserModel): The account the link points at.

        Returns:
            bool: ``True`` when the account refuses emailed links. Always
            ``False`` under the default ``refuses_email_link=None``.
        """
        predicate = self.refuses_email_link
        if predicate is None:
            return False
        return predicate(user)

    async def _refuse_email_link(
        self,
        session: AsyncSession,
    ) -> NoReturn:
        """Persist the spent token, then raise the typed ``403``.

        Called only after :meth:`_consume_token` staged the ``used_at``
        write in the caller's session. The raise travels out through the
        request's session dependency, whose teardown rolls the unit of
        work back — without the commit the token would come back to life
        and a leaked link would stay redeemable. Same reasoning as
        :meth:`_revoke_on_replay`: a flush is not enough once the caller
        raises. The consumed token is the only write these methods stage
        before the refusal, so nothing else rides along.

        The class comes from ``self.exceptions.email_link_forbidden`` so a
        product keeps the ``code`` its clients already handle, and the
        ``message_key`` pins the SDK's translation even when the class is
        swapped.

        Args:
            session (AsyncSession): Active session holding the staged
                token consumption.

        Raises:
            ForbiddenException: ``exceptions.email_link_forbidden`` with
                the ``EMAIL_LINK_FORBIDDEN`` message key (``403`` by
                default).
        """
        await session.commit()
        raise self.exceptions.email_link_forbidden(message_key="EMAIL_LINK_FORBIDDEN")
