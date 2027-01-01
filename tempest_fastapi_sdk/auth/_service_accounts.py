"""Signup, activation and password login of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth._service_core import SIGNUP_PROTECTED_FIELDS
from tempest_fastapi_sdk.auth._service_dependencies import AuthDependencyFlows
from tempest_fastapi_sdk.auth._service_mail import (
    CREDENTIAL_CHANGE_SPENT_PURPOSES,
)
from tempest_fastapi_sdk.auth.schemas import (
    ActivationToken,
    ActivationWithheld,
)
from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.db.integrity import (
    IntegrityViolationEnum,
    parse_integrity_error,
)
from tempest_fastapi_sdk.db.mixins import LastActiveMixin
from tempest_fastapi_sdk.db.user_token_model import (
    UserTokenPurposeEnum,
)
from tempest_fastapi_sdk.exceptions import (
    ConflictException,
)
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
    )
    from typing import Any

    from tempest_fastapi_sdk.db.user_model import BaseUserModel


class AuthAccountFlows(AuthDependencyFlows):
    """Signup, activation and password login of :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    async def signup(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        name: str | None = None,
        fields: Mapping[str, Any] | None = None,
    ) -> tuple[BaseUserModel, ActivationToken | ActivationWithheld | None]:
        """Create a user row and (optionally) issue an activation token.

        The second tuple slot says how the account gets active, and each
        of its three values means one thing only:

        * ``None`` — ``AUTH_AUTO_ACTIVATE`` is true and the user is born
          ``is_active=True``; the caller can mint JWTs right away. The
          ``refuses_email_link`` predicate is not consulted, because an
          account born active depends on no link.
        * :class:`ActivationToken` — the user is inserted with
          ``is_active=False`` and an activation token is persisted (and
          mailed, when ``EmailUtils`` is wired) for the caller to surface.
        * :class:`ActivationWithheld` — the user is inserted with
          ``is_active=False`` but ``refuses_email_link`` matches the new
          row, so no token is persisted and no mail is sent: the link
          would only answer ``EMAIL_LINK_FORBIDDEN`` when used. The
          predicate sees the row as inserted, with ``fields`` applied and
          before any ``on_signup`` hook of the router runs. The caller
          must not mint JWTs for it, and should answer the way it answers
          a pending signup, so the refusal cannot be enumerated.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Account email — normalized to lowercase.
            password (str): Plaintext password; length is enforced
                against ``AUTH_PASSWORD_MIN_LENGTH``.
            name (str | None): Optional display name; passed
                through to the model when the column exists.
            fields (Mapping[str, Any] | None): Extra column values set on
                the new row **before** the insert, which is what lets a
                product fill a ``NOT NULL`` column the SDK does not know
                about (a phone, a document). Each key must be a mapped
                column of ``user_model`` outside
                :data:`SIGNUP_PROTECTED_FIELDS` and the model's
                ``__secret_columns__``. ``None`` (default) sets nothing
                extra.

        Returns:
            tuple[BaseUserModel, ActivationToken | ActivationWithheld | None]:
            The persisted user and how it gets active — ``None`` when born
            active, the token to surface, or the marker that the link was
            withheld.

        Raises:
            IntegrationDisabledException: When ``AUTH_AUTO_ACTIVATE`` is
                off and the e-mail integration is switched off — see
                :meth:`require_mail_delivery`. Raised before any row is
                written.
            EmailDeliveryException: When the activation mail could not be
                sent (``503 EMAIL_UNAVAILABLE``). The user and token rows
                are flushed but not committed, so the caller's rollback
                drops them — ``make_auth_router`` never reaches its commit
                and the request session discards both. Signup already
                answers ``409`` for a taken address, so the ``503`` tells
                a caller nothing it could not learn there.
            ValueError: When ``fields`` names something that is not a
                column of ``user_model``, or a protected column; and when
                the insert is refused because a ``NOT NULL`` column got no
                value — a wiring defect, so the message names the column
                instead of surfacing a bare ``IntegrityError``.
            ValidationException: When the password is too short.
            ConflictException: When the email, or another unique column,
                is already taken. For a column other than ``email`` the
                row is refused by the database, and ``details["columns"]``
                carries what the server named; the session must then be
                rolled back before reuse, as after any failed flush.
        """
        if not self.auth_settings.AUTH_AUTO_ACTIVATE:
            self.require_mail_delivery()
        user = await self._insert_user(
            session,
            email=email,
            password=password,
            name=name,
            fields=fields,
            is_active=self.auth_settings.AUTH_AUTO_ACTIVATE,
        )

        if self.auth_settings.AUTH_AUTO_ACTIVATE:
            return user, None
        if self.email_link_refused(user):
            return user, ActivationWithheld(user_id=user.id)

        activation = await self._issue_token(
            session,
            user_id=user.id,
            purpose=UserTokenPurposeEnum.ACTIVATION,
            ttl_seconds=self.auth_settings.AUTH_ACTIVATION_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_ACTIVATION_URL_TEMPLATE,
            payload=self._mailed_address(user),
        )
        await self._maybe_send_activation_email(user, activation)
        return user, ActivationToken(
            user_id=user.id,
            token=activation[0],
            url=activation[1],
            expires_at=activation[2],
        )

    async def admin_create_user(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        name: str | None = None,
        fields: Mapping[str, Any] | None = None,
        is_admin: bool = False,
    ) -> BaseUserModel:
        """Create an active account with a password chosen by an administrator.

        The back-office twin of :meth:`signup`, for a product where accounts
        are born in an admin panel and nobody receives a link: no activation
        token is minted, no mail is sent, and therefore
        :meth:`require_mail_delivery` is not consulted — the call works with
        the e-mail integration switched off and ``ENV`` unset (production).
        Everything else is :meth:`signup`'s own path: the e-mail is
        normalized, ``fields`` is checked against the same protected columns,
        the password policy is the same, and a taken e-mail or unique column
        raises the same :class:`ConflictException`.

        ``email_verified_at`` is left unset: the administrator typed the
        address, and nobody proved control of the mailbox. The
        ``refuses_email_link`` predicate is not consulted, since no link is
        involved. The caller is the authority — guard the route that calls
        this with :meth:`require_admin` or the panel's own session.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The row is
                flushed, not committed.
            email (str): Account e-mail — normalized to lowercase.
            password (str): Plaintext password, checked against the policy.
            name (str | None): Optional display name; set when the model has
                a ``name`` column.
            fields (Mapping[str, Any] | None): Extra column values, with the
                same rules as ``signup(fields=...)``.
            is_admin (bool): Whether the new account is an administrator.
                ``False`` by default; it is a parameter, not a ``fields`` key,
                because ``is_admin`` is a protected column.

        Returns:
            BaseUserModel: The persisted user, ``is_active=True``.

        Raises:
            ValueError: When ``fields`` names a protected column or something
                that is not a column, or a ``NOT NULL`` column got no value.
            ValidationException: When the password breaks the policy.
            ConflictException: When the e-mail, or another unique column, is
                already taken.
        """
        return await self._insert_user(
            session,
            email=email,
            password=password,
            name=name,
            fields=fields,
            is_active=True,
            is_admin=is_admin,
        )

    async def admin_set_password(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        new_password: str,
        revoke_sessions: bool = True,
        revoke_passkeys: bool = True,
    ) -> BaseUserModel:
        """Replace an account's password on an administrator's authority.

        The back-office twin of :meth:`confirm_password_reset`: no token, no
        mail, so :meth:`require_mail_delivery` is not consulted. The new
        password goes through the same policy, and the same defaults apply,
        because someone other than the owner just chose the password: every
        refresh token of the user is revoked (:meth:`revoke_user_sessions`)
        and every passkey is removed (:meth:`revoke_user_passkeys`), in the
        session the caller commits. Access tokens already issued live until
        their short TTL ends; stateless refresh tokens (no
        ``refresh_token_model``) have no row to revoke. An MFA enrollment is
        kept — reset it with :meth:`mfa_reset` when that is the intent.

        The caller is the authority — guard the route that calls this with
        :meth:`require_admin` or the panel's own session.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The change is
                flushed, not committed.
            user_id (UUID): The account whose password is replaced.
            new_password (str): Plaintext replacement password.
            revoke_sessions (bool): Revoke every refresh token of the user
                (default). ``False`` is the explicit opt-out.
            revoke_passkeys (bool): Delete every WebAuthn credential of the
                user (default). ``False`` is the explicit opt-out. Without a
                ``webauthn_credential_model`` there is nothing to delete.

        Returns:
            BaseUserModel: The user whose password was replaced.

        Raises:
            ValidationException: When the new password breaks the policy.
                Raised before the account is read.
            NotFoundException: When no user has ``user_id``.
        """
        self._enforce_password_policy(new_password)
        user = await self.get_user(user_id, session)
        user.hashed_password = await self.passwords.hash_async(new_password)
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

    async def _insert_user(
        self,
        session: AsyncSession,
        *,
        email: str,
        password: str,
        name: str | None,
        fields: Mapping[str, Any] | None,
        is_active: bool,
        is_admin: bool = False,
    ) -> BaseUserModel:
        """Insert a user row through the checks every creation path shares.

        :meth:`signup` and :meth:`admin_create_user` differ only in what
        happens around the insert (a mail gate and an activation token for
        the first, neither for the second), so the insert itself lives here
        once: ``fields`` is checked, the password policy is enforced, the
        e-mail is normalized and looked up, and a refused flush is
        translated by :meth:`_signup_integrity_error`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Account e-mail, normalized here.
            password (str): Plaintext password, checked and hashed here.
            name (str | None): Optional display name.
            fields (Mapping[str, Any] | None): Extra column values.
            is_active (bool): The ``is_active`` the row is born with.
            is_admin (bool): Set ``is_admin=True`` on the row. ``False``
                leaves the model default.

        Returns:
            BaseUserModel: The flushed and refreshed user.

        Raises:
            ValueError: On a protected or unknown ``fields`` key, or a
                ``NOT NULL`` column without a value.
            ValidationException: When the password breaks the policy.
            ConflictException: When the e-mail or another unique column is
                taken.
        """
        extra = dict(fields or {})
        self._check_signup_fields(extra)
        self._enforce_password_policy(password)
        normalized = email.strip().lower()
        existing = await session.execute(
            select(self.user_model).where(
                self.user_model.email == normalized,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise self.exceptions.email_taken(
                message="email already in use",
                details={"email": normalized},
            )

        user = self.user_model(email=normalized, is_active=is_active)
        if is_admin:
            user.is_admin = True
        user.hashed_password = await self.passwords.hash_async(password)
        if name is not None and hasattr(user, "name"):
            user.name = name
        for key, value in extra.items():
            setattr(user, key, value)
        session.add(user)
        try:
            await session.flush()
        except IntegrityError as error:
            raise self._signup_integrity_error(error) from error
        await session.refresh(user)
        return user

    def signup_column_names(self) -> frozenset[str]:
        """Return the ``user_model`` columns ``signup(fields=...)`` accepts.

        Every mapped column attribute, minus
        :meth:`signup_protected_fields`. ``make_auth_router`` uses it to
        forward only those fields of a ``signup_schema`` that are columns,
        leaving the rest (a terms checkbox, a captcha answer) to
        ``on_signup``.

        Returns:
            frozenset[str]: The assignable column attribute names.
        """
        columns = {attribute.key for attribute in inspect(self.user_model).column_attrs}
        return frozenset(columns - self.signup_protected_fields())

    def signup_protected_fields(self) -> frozenset[str]:
        """Return the ``user_model`` columns ``signup(fields=...)`` refuses.

        :data:`SIGNUP_PROTECTED_FIELDS` plus every column the model declares
        in ``__secret_columns__`` along its MRO
        (:meth:`~tempest_fastapi_sdk.BaseModel.get_secret_columns`): a
        column the project marks as a secret is a credential, and a sign-up
        form never decides a credential. A model with
        :class:`~tempest_fastapi_sdk.db.LastActiveMixin` adds
        ``last_active_at``, which the service writes; a column of that name
        the project declared itself stays settable.

        Returns:
            frozenset[str]: The protected column names.
        """
        protected = SIGNUP_PROTECTED_FIELDS | self.user_model.get_secret_columns()
        if issubclass(self.user_model, LastActiveMixin):
            protected |= {"last_active_at"}
        return protected

    def _check_signup_fields(self, fields: Mapping[str, Any]) -> None:
        """Refuse ``signup(fields=...)`` keys the service will not set.

        Args:
            fields (Mapping[str, Any]): The extra column values.

        Raises:
            ValueError: When a key is protected or not a column.
        """
        protected = sorted(set(fields) & self.signup_protected_fields())
        if protected:
            raise ValueError(
                f"signup(fields=...) cannot set protected columns: {protected}"
            )
        unknown = sorted(set(fields) - self.signup_column_names())
        if unknown:
            raise ValueError(
                f"signup(fields=...) keys are not columns of "
                f"{self.user_model.__name__}: {unknown}"
            )

    def _signup_integrity_error(self, error: IntegrityError) -> Exception:
        """Translate a refused signup insert into the error to raise.

        A unique violation is a ``409`` the client can act on: a second
        signup with the same phone, or the same email arriving between
        the duplicate check and the insert. The email case raises
        ``exceptions.email_taken``, the same class the duplicate check
        raises, so the product's ``code`` does not depend on which of the
        two caught it. A ``NOT NULL`` violation is a
        wiring defect on the product side — a column the model requires
        and nobody passed in ``fields`` — so it stays a server error, but
        one that names the column.

        Args:
            error (IntegrityError): The error the flush raised.

        Returns:
            Exception: A :class:`ConflictException` for a unique
            violation, a :class:`ValueError` for a ``NOT NULL`` one, or
            ``error`` itself for anything else.
        """
        failure = parse_integrity_error(error)
        if failure.kind is IntegrityViolationEnum.UNIQUE:
            column = failure.column
            conflict = (
                self.exceptions.email_taken if column == "email" else ConflictException
            )
            return conflict(
                message=(
                    f"{column} already in use" if column else "account already exists"
                ),
                details={
                    "columns": list(failure.columns),
                    "constraint": failure.constraint,
                },
                field=column,
            )
        if failure.kind is IntegrityViolationEnum.NOT_NULL:
            return ValueError(
                f"signup could not insert {self.user_model.__name__}: column "
                f"{failure.column!r} is NOT NULL and got no value; pass it in "
                "signup(fields=...) or give the column a default"
            )
        return error

    async def activate(
        self,
        session: AsyncSession,
        *,
        token: str,
    ) -> BaseUserModel:
        """Consume an activation token and flip ``is_active`` on the user.

        ``email_verified_at`` is stamped too, but only when the link proved
        the mailbox — see :meth:`_record_email_proof`. An activation whose
        link came back in the HTTP response activates the account and
        leaves the column alone.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token from the activation URL.

        Returns:
            BaseUserModel: The freshly-activated user.

        Raises:
            InvalidTokenException: When the token is malformed,
                expired, already used, or doesn't match a row.
            ForbiddenException: When ``refuses_email_link`` matches the
                account — ``exceptions.email_link_forbidden``. The token
                is consumed, the spend is committed, and ``is_active`` is
                left untouched.
        """
        record = await self._consume_token(
            session,
            token=token,
            purpose=UserTokenPurposeEnum.ACTIVATION,
        )
        user: BaseUserModel | None = await session.get(self.user_model, record.user_id)
        if user is None:
            raise self.exceptions.invalid_token(
                message="token references a missing user"
            )
        if self.email_link_refused(user):
            await self._refuse_email_link(session)
        user.is_active = True
        self._record_email_proof(user, record)
        await session.flush()
        await session.refresh(user)
        return user

    async def request_activation(
        self,
        session: AsyncSession,
        *,
        email: str,
    ) -> ActivationToken | None:
        """Re-issue the activation link for an inactive account.

        The signup email is sent once. When it does not arrive — a typo in
        a spam filter, a bounced relay, a closed tab — the account is
        stuck: signing up again conflicts on the email, logging in is
        refused because the user is inactive, and
        :meth:`request_email_verification` needs a bearer token that only a
        successful login hands out. This is the way back in, and it needs
        no credentials by design.

        "Inactive" includes an account an operator deactivated
        (``is_active=False``, e.g. ``tempest user deactivate``): the link
        goes to it too, and opening it makes the account active again.
        That is intended — deactivation blocks login, and the holder of
        the mailbox can reactivate it on their own. To close the account
        for good, match it with the ``refuses_email_link`` predicate, which
        this flow answers with no token and no mail.

        Nothing is leaked about the address. An unknown email, an already
        active account and a genuine re-send are indistinguishable to the
        caller: all three return ``None`` unless the token is meant to be
        surfaced, and the route answers ``202`` either way. An active
        account is deliberately *not* re-activated or re-mailed — the link
        would authorize nothing and the mail would only tell a stranger
        that the address has an account here. An account the predicate
        ``refuses_email_link`` matches is answered the same way: no token,
        no mail, ``None``.

        Under ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` an active account
        without ``email_verified_at`` cannot sign in to ask for its own
        link, so this flow mails it the verification link instead.

        A mail the SMTP server does not take is answered the same way too:
        the :class:`~tempest_fastapi_sdk.exceptions.EmailDeliveryException`
        is logged at ``ERROR`` and swallowed, nothing is stored (the
        previous link keeps working), and ``None`` comes back — a ``503``
        here would exist only for registered pending accounts, which is
        the enumeration this flow avoids. See
        :meth:`_issue_token_after_mail`.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Account email, matched case-insensitively.

        Returns:
            ActivationToken | None: The token bundle when the caller
            surfaces the link (``AUTH_RETURN_TOKEN_IN_RESPONSE``) and the
            account was indeed pending; ``None`` otherwise, including when
            the mail failed or no ``EmailUtils`` is wired.

        Raises:
            IntegrationDisabledException: When the e-mail integration is
                switched off — see :meth:`require_mail_delivery`.
        """
        self.require_mail_delivery()
        normalized = email.strip().lower()
        user_result = await session.execute(
            select(self.user_model).where(
                self.user_model.email == normalized,
            )
        )
        user: BaseUserModel | None = user_result.scalar_one_or_none()
        if user is None or self.email_link_refused(user):
            return None
        if user.is_active:
            if (
                self.auth_settings.AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL
                and user.email_verified_at is None
                and account_is_live(user)
            ):
                await self._mail_verification_link(session, user)
            return None

        activation = await self._issue_token_after_mail(
            session,
            user=user,
            purpose=UserTokenPurposeEnum.ACTIVATION,
            ttl_seconds=self.auth_settings.AUTH_ACTIVATION_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_ACTIVATION_URL_TEMPLATE,
            mail=self._maybe_send_activation_email,
            payload=self._mailed_address(user),
        )
        if activation is None:
            return None

        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return ActivationToken(
                user_id=user.id,
                token=activation[0],
                url=activation[1],
                expires_at=activation[2],
            )
        return None

    async def login(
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
        ``is_active`` check, so neither the body nor the response time
        separates the three refusals.

        ``AUTH_REVEAL_INACTIVE_ACCOUNT`` changes one branch only: the
        **right** password on a deactivated account raises
        ``exceptions.account_inactive`` (``403`` ``ACCOUNT_INACTIVE`` by
        default) instead of the generic refusal, so the owner learns why
        they cannot get in. The password is still verified first, so a
        wrong one stays the generic refusal and the cost stays one
        bcrypt.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            email (str): Login identifier.
            password (str): Plaintext password.

        Returns:
            BaseUserModel: The authenticated user.

        Raises:
            UnauthorizedException: On any failure — wrong password,
                missing user, inactive user (``exceptions.invalid_credentials``).
                The message is deliberately generic so attackers can't
                enumerate accounts.
            ForbiddenException: When ``AUTH_REVEAL_INACTIVE_ACCOUNT`` is on
                and the right password opens a deactivated account
                (``exceptions.account_inactive``), or when
                ``AUTH_LOGIN_REQUIRES_VERIFIED_EMAIL`` is on and the address
                was never proven (``exceptions.email_not_verified``).
        """
        normalized = email.strip().lower()
        user_result = await session.execute(
            select(self.user_model).where(
                self.user_model.email == normalized,
            )
        )
        user_obj = user_result.scalar_one_or_none()
        user: BaseUserModel | None = user_obj
        if user is None:
            await self.passwords.dummy_verify_async(password)
            raise self.exceptions.invalid_credentials(
                message="invalid email or password"
            )
        if not await self.passwords.verify_async(password, user.hashed_password):
            raise self.exceptions.invalid_credentials(
                message="invalid email or password"
            )
        if not account_is_live(user):
            if self.auth_settings.AUTH_REVEAL_INACTIVE_ACCOUNT:
                raise self.inactive_account_error()
            raise self.exceptions.invalid_credentials(
                message="invalid email or password"
            )
        self.require_verified_login(user)
        user.last_login_at = utcnow()
        await session.flush()
        await session.refresh(user)
        return user
