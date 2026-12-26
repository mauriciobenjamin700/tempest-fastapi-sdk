"""Admin authentication backends — pluggable, default backed by BaseUserModel."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any, Generic, TypeVar, cast
from uuid import UUID

from sqlalchemy import or_, select, update

from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.db.mixins import MFAMixin
from tempest_fastapi_sdk.db.user_model import BaseUserModel
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.password import PasswordUtils
from tempest_fastapi_sdk.utils.throttle import login_throttle_key

if TYPE_CHECKING:
    from sqlalchemy import CursorResult
    from sqlalchemy.ext.asyncio import AsyncSession


class AdminAuthError(Exception):
    """Raised by authentication backends when credentials are rejected.

    Captures the user-facing message the login template should render
    alongside the HTTP status code (default 401). Specific failure
    reasons should map to subclasses of this base exception for
    granular templating.
    """

    def __init__(
        self,
        message: str = "Invalid credentials",
        *,
        status_code: int = 401,
    ) -> None:
        """Initialize the error.

        Args:
            message (str): The end-user-facing message.
            status_code (int): HTTP status code to attach.
        """
        super().__init__(message)
        self.message: str = message
        self.status_code: int = status_code


PrincipalT = TypeVar("PrincipalT")
"""The type of the value :meth:`AdminAuthBackend.authenticate` returns."""


class AdminAuthBackend(ABC, Generic[PrincipalT]):
    """Abstract base for admin authentication.

    Implementations receive a session-bound async DB session per
    login attempt; the default :class:`UserModelAuthBackend` queries
    a :class:`BaseUserModel` subclass and enforces ``is_admin=True``.
    Custom backends can use the same protocol to integrate LDAP,
    OAuth, IAM tokens, etc.

    The class is generic in the *principal* — the value ``authenticate``
    returns and every other method consumes. Parameterizing it is what
    makes that contract checkable::

        class LdapAuthBackend(AdminAuthBackend[LdapEntry]):
            def display_name(self, principal: LdapEntry) -> str:
                return principal.common_name

    Subclassing without a parameter stays valid and resolves to
    ``AdminAuthBackend[Any]``, which is the behaviour that shipped before
    the class was generic — nothing has to change to keep working.
    """

    @abstractmethod
    async def authenticate(
        self,
        session: AsyncSession,
        *,
        identifier: str,
        password: str,
    ) -> PrincipalT:
        """Verify credentials and return the authenticated principal.

        Args:
            session (AsyncSession): A live DB session.
            identifier (str): The login identifier (typically email).
            password (str): The plaintext password.

        Returns:
            PrincipalT: The authenticated principal. The admin router
            calls :meth:`principal_id` on the return value to derive the
            session payload. Typically a :class:`BaseUserModel` row.

        Raises:
            AdminAuthError: On any rejection (unknown user, wrong
                password, not an admin, disabled account).
        """

    @abstractmethod
    async def load_principal(
        self,
        session: AsyncSession,
        principal_id: str,
    ) -> PrincipalT | None:
        """Reload the principal from storage given its ID.

        Called on every request once the session cookie has been
        validated. Returning ``None`` invalidates the session.

        Args:
            session (AsyncSession): A live DB session.
            principal_id (str): The identifier produced by
                :meth:`principal_id` at login.

        Returns:
            PrincipalT | None: The reloaded principal, or ``None`` when
            it no longer exists or no longer has admin access.
        """

    @abstractmethod
    def principal_id(self, principal: PrincipalT) -> str:
        """Return a stable identifier for the authenticated principal.

        Args:
            principal (PrincipalT): The value returned by
                :meth:`authenticate`.

        Returns:
            str: The identifier serialized into the session cookie.
        """

    def display_name(self, principal: PrincipalT) -> str:
        """Return a human-readable label for the principal.

        Defaults to the principal's ``email`` attribute (or its repr
        when missing); override for richer labels.

        Args:
            principal (PrincipalT): The principal.

        Returns:
            str: A label suitable for the admin header bar.
        """
        email = getattr(principal, "email", None)
        return str(email) if email else repr(principal)

    def is_admin_account(self, target: object) -> bool:
        """Whether ``target`` is an account that can itself use the admin.

        The impersonation flow (``AdminModel(impersonate=...)``) refuses
        such a target: entering as another operator would turn one admin's
        grant into another's, and the audit trail would credit the wrong
        person. The default reads a truthy ``is_admin`` attribute, which is
        what :class:`~tempest_fastapi_sdk.db.BaseUserModel` carries; override
        it when admin access is decided by something else (a role column,
        a group).

        Args:
            target (object): The row the operator asked to enter as.

        Returns:
            bool: ``True`` to refuse the impersonation.
        """
        return bool(getattr(target, "is_admin", False))

    async def load_account(
        self, session: AsyncSession, account_id: str
    ) -> PrincipalT | None:
        """Load the account with ``account_id`` without any sign-in filter.

        :meth:`is_admin_identity` asks :meth:`is_admin_account` about what
        this returns, so an admin that :meth:`load_principal` drops —
        inactive, revoked, missing MFA — is still recognised as an admin.
        The default returns ``None`` (the base class does not know where
        accounts live); a backend whose :meth:`load_principal` filters
        should override it. The account is the same kind of object the
        backend signs in, only without the sign-in filter.

        Args:
            session (AsyncSession): A live DB session.
            account_id (str): The account's id, as text.

        Returns:
            PrincipalT | None: The account, or ``None`` when unknown.
        """
        return None

    async def is_admin_identity(self, session: AsyncSession, account_id: str) -> bool:
        """Whether ``account_id`` names an account that can use the admin.

        The impersonation flow asks this about the ``id`` that goes into the
        credential, on top of :meth:`is_admin_account` on the row, so a
        model whose rows share their primary key with the user table (a 1:1
        profile) cannot hand out an admin's identity. The default answers
        ``True`` when :meth:`load_principal` finds a principal for that id,
        or when :meth:`load_account` returns an account
        :meth:`is_admin_account` calls an admin. A custom backend whose
        ``load_principal`` filters (inactive, MFA) must override
        :meth:`load_account` or this method, or such an admin passes.

        Args:
            session (AsyncSession): A live DB session.
            account_id (str): The account's id, as text.

        Returns:
            bool: ``True`` to refuse the impersonation.
        """
        if await self.load_principal(session, account_id) is not None:
            return True
        account = await self.load_account(session, account_id)
        return account is not None and self.is_admin_account(account)

    def credential_fingerprint(self, principal: PrincipalT) -> str | None:
        """Return a value that changes whenever the principal's credential does.

        The admin router stores a keyed digest of it in the session cookie
        at sign-in and compares it on every request, so changing the
        password (or whatever the fingerprint covers) ends every session
        issued before the change. Defaults to ``None``: the session is not
        bound to any credential, which suits backends whose credential the
        SDK cannot see (LDAP, OAuth). Override to opt in.

        Args:
            principal (PrincipalT): The authenticated principal.

        Returns:
            str | None: The fingerprint, or ``None`` to bind nothing.
        """
        return None

    def mfa_enabled(self, principal: PrincipalT) -> bool:
        """Whether ``principal`` must pass a TOTP challenge after login.

        Defaults to ``False`` so non-user backends (LDAP, OAuth) skip
        the second factor unless they opt in. Override to gate the
        login behind MFA.

        Args:
            principal (PrincipalT): The authenticated principal.

        Returns:
            bool: ``True`` to require the TOTP step.
        """
        return False

    def verify_mfa(self, principal: PrincipalT, code: str) -> bool:
        """Verify a submitted TOTP ``code`` for ``principal``.

        Only called when :meth:`mfa_enabled` returned ``True``. The
        default rejects everything; backends that enable MFA must
        override it.

        Args:
            principal (PrincipalT): The authenticated principal.
            code (str): The 6-digit code from the authenticator app.

        Returns:
            bool: ``True`` when the code is valid.
        """
        return False

    async def claim_mfa_step(
        self,
        session: AsyncSession,
        principal: PrincipalT,
        code: str,
    ) -> bool:
        """Accept ``code`` for ``principal`` at most once.

        The admin MFA route calls this, not :meth:`verify_mfa`, so a
        backend that can record which code it accepted refuses the same
        code twice. The default delegates to :meth:`verify_mfa` and keeps
        no record: a custom backend that stores its own TOTP state
        overrides this method to persist the accepted step, as
        :class:`UserModelAuthBackend` does.

        Args:
            session (AsyncSession): The request's DB session. A write is
                executed but not committed; the caller commits.
            principal (PrincipalT): The authenticated principal.
            code (str): The 6-digit code from the authenticator app.

        Returns:
            bool: ``True`` when the code is valid and was not accepted
            before.
        """
        return self.verify_mfa(principal, code)

    async def resolve_login_keys(
        self,
        session: AsyncSession,
        keys: set[str],
    ) -> dict[str, str]:
        """Resolve hashed login throttle keys back to readable identifiers.

        The Blocks screen calls this only when at least one
        ``IDENTIFIER`` key is currently blocked. The default returns ``{}``
        so custom backends without a user table keep working and display the
        key hash prefix instead.

        Args:
            session (AsyncSession): A live DB session.
            keys (set[str]): Login throttle keys to resolve (e.g.
                ``{"login:<sha256>"}``).

        Returns:
            dict[str, str]: Mapping from matched throttle key to readable
            identifier.
        """
        return {}


class UserModelAuthBackend(AdminAuthBackend[BaseUserModel]):
    """Default backend backed by :class:`BaseUserModel`.

    Authenticates by selecting the row whose ``email`` matches the
    inbound identifier (case-insensitive), verifying the password via
    :class:`tempest_fastapi_sdk.utils.PasswordUtils` and enforcing both
    ``is_admin=True`` and ``is_active=True``. The
    :attr:`last_login_at` column is stamped on every successful login.

    Who counts as an admin is :meth:`is_authorized` — ``is_admin`` by
    default. A service that authorizes by its own role column overrides
    that one method instead of re-implementing :meth:`authenticate` and
    :meth:`load_principal`, which is where the timing-safe password
    check lives.

    Args:
        user_model (type[BaseUserModel]): The concrete model class.
            Must be a subclass of :class:`BaseUserModel`.
    """

    def __init__(
        self,
        user_model: type[BaseUserModel],
        *,
        mfa_issuer: str = "Admin",
        mfa_window: int = 1,
        require_mfa: bool = False,
    ) -> None:
        """Initialize the backend.

        Args:
            user_model (type[BaseUserModel]): The user model to query.
            mfa_issuer (str): Issuer label used when verifying TOTP
                codes (matches what the authenticator app stored).
            mfa_window (int): TOTP clock-drift tolerance in 30s steps.
            require_mfa (bool): Refuse ``/admin`` to an account without
                MFA enrolled (:meth:`mfa_enabled`). Login answers
                ``"MFA enrollment required for /admin"`` (``401``, on the
                login page) — only after the password is right, like the
                other account checks — and :meth:`load_principal` drops
                the session of an account whose MFA was turned off after
                it signed in. The admin has **no** enrollment screen:
                enrollment happens out of band, through the
                ``/auth/mfa/enroll`` + ``/auth/mfa/confirm`` routes of
                :func:`~tempest_fastapi_sdk.auth.make_auth_router` or
                ``tempest user create --require-mfa`` on the CLI. Default
                ``False``: MFA is asked for only from accounts that
                enrolled.

        Raises:
            TypeError: When ``user_model`` is not a subclass of
                :class:`BaseUserModel`.
        """
        if not isinstance(user_model, type) or not issubclass(
            user_model, BaseUserModel
        ):
            raise TypeError(
                "user_model must be a subclass of BaseUserModel",
            )
        self.user_model: type[BaseUserModel] = user_model
        self.mfa_issuer: str = mfa_issuer
        self.mfa_window: int = mfa_window
        self.require_mfa: bool = require_mfa
        self._password_utils: PasswordUtils | None = None

    def is_authorized(self, user: BaseUserModel) -> bool:
        """Whether ``user`` may use ``/admin``.

        The single authorization decision both :meth:`authenticate` and
        :meth:`load_principal` consult, so a revoked role ends the next
        request's session as well as the next login. Override it to
        authorize by something other than ``is_admin`` — a role column,
        a group membership already loaded on the row. It runs only for
        an active account whose password was right, and must not touch
        the database (it is synchronous on purpose: the row is already
        loaded).

        Args:
            user (BaseUserModel): The loaded account.

        Returns:
            bool: ``True`` to let the account in. Default:
            ``bool(user.is_admin)``.
        """
        return bool(user.is_admin)

    async def authenticate(
        self,
        session: AsyncSession,
        *,
        identifier: str,
        password: str,
    ) -> BaseUserModel:
        """Verify credentials against the configured user model.

        The password is checked before anything about the account is
        revealed. An unknown address pays a bcrypt check against a
        throwaway hash (:meth:`PasswordUtils.dummy_verify`, on one instance
        kept by the backend so the hash is built once, not per attempt),
        and every
        wrong password — unknown, non-admin, disabled or admin account —
        is refused with the same ``"Invalid credentials"``. Only a caller
        who already knows the password learns that the account is disabled,
        not authorized (:meth:`is_authorized`) or, under
        ``require_mfa=True``, missing MFA enrollment. Checking
        ``is_active`` and ``is_admin`` first let anyone with a list of
        addresses read which ones are admins, and which are disabled, off
        the error message and the response time.

        Args:
            session (AsyncSession): A live DB session.
            identifier (str): The user's email.
            password (str): The plaintext password.

        Returns:
            BaseUserModel: The authenticated row with
            :attr:`last_login_at` already stamped.

        Raises:
            AdminAuthError: On any rejection.
        """
        normalized = self.user_model.normalize_email(identifier)
        result = await session.execute(
            select(self.user_model).where(self.user_model.email == normalized)
        )
        user = result.scalar_one_or_none()
        if user is None:
            if self._password_utils is None:
                self._password_utils = PasswordUtils()
            await self._password_utils.dummy_verify_async(password)
            raise AdminAuthError("Invalid credentials")
        if not await asyncio.to_thread(user.check_password, password):
            raise AdminAuthError("Invalid credentials")
        if not account_is_live(user):
            raise AdminAuthError("Account disabled")
        if not self.is_authorized(user):
            raise AdminAuthError("This account is not authorized for /admin")
        if self.require_mfa and not self.mfa_enabled(user):
            raise AdminAuthError("MFA enrollment required for /admin")
        user.last_login_at = utcnow()
        await session.commit()
        await session.refresh(user)
        return user

    async def load_principal(
        self,
        session: AsyncSession,
        principal_id: str,
    ) -> BaseUserModel | None:
        """Reload the user by ID, ensuring they still qualify for admin.

        Returns ``None`` when the user no longer exists, has been
        deactivated, is no longer :meth:`is_authorized`, or — under
        ``require_mfa=True`` — turned MFA off after signing in.

        Args:
            session (AsyncSession): A live DB session.
            principal_id (str): The UUID hex string from the cookie.

        Returns:
            BaseUserModel | None: The user row, or ``None``.
        """
        try:
            uid = UUID(principal_id)
        except (ValueError, TypeError):
            return None
        result = await session.execute(
            select(self.user_model).where(self.user_model.id == uid)
        )
        user = result.scalar_one_or_none()
        if user is None or not account_is_live(user) or not self.is_authorized(user):
            return None
        if self.require_mfa and not self.mfa_enabled(user):
            return None
        return user

    def is_admin_account(self, target: object) -> bool:
        """Whether ``target`` can sign into the admin itself.

        A row of :attr:`user_model` answers what :meth:`is_authorized`
        answers, so a backend that authorizes by role refuses impersonating
        that role too; any row also counts when it carries a truthy
        ``is_admin``.

        Args:
            target (object): The row the operator asked to enter as.

        Returns:
            bool: ``True`` to refuse the impersonation.
        """
        if bool(getattr(target, "is_admin", False)):
            return True
        return isinstance(target, self.user_model) and self.is_authorized(target)

    async def load_account(
        self, session: AsyncSession, account_id: str
    ) -> BaseUserModel | None:
        """Load the :attr:`user_model` row whatever its sign-in state.

        Unlike :meth:`load_principal`, an inactive or MFA-less admin comes
        back, so :meth:`is_admin_identity` still refuses impersonating it.

        Args:
            session (AsyncSession): A live DB session.
            account_id (str): The account's id, as text.

        Returns:
            BaseUserModel | None: The row, or ``None`` for an unknown or
            malformed id.
        """
        try:
            uid = UUID(account_id)
        except (ValueError, TypeError):
            return None
        result = await session.execute(
            select(self.user_model).where(self.user_model.id == uid)
        )
        return result.scalar_one_or_none()

    def principal_id(self, principal: BaseUserModel) -> str:
        """Return the ``id`` UUID hex for serialization.

        Args:
            principal (BaseUserModel): The authenticated row.

        Returns:
            str: The UUID as ``str``.
        """
        return str(principal.id)

    def credential_fingerprint(self, principal: BaseUserModel) -> str | None:
        """Fingerprint the password hash and the TOTP secret.

        A new password writes a new bcrypt hash (fresh salt included), and
        re-enrolling MFA writes a new secret, so either change ends every
        admin session issued before it. The value never leaves the server
        as-is: the router stores only an HMAC of it keyed with the admin
        ``secret_key``.

        Args:
            principal (BaseUserModel): The authenticated row.

        Returns:
            str | None: The fingerprint.
        """
        totp_secret = (
            (principal.totp_secret or "") if isinstance(principal, MFAMixin) else ""
        )
        return f"{principal.hashed_password}\x00{totp_secret}"

    def mfa_enabled(self, principal: BaseUserModel) -> bool:
        """Whether the user has completed MFA enrollment.

        True when the user carries a populated ``totp_secret`` and a
        non-null ``totp_enabled_at`` (from
        :class:`tempest_fastapi_sdk.db.MFAMixin`). Users without the mixin
        simply never enable MFA.

        Args:
            principal (BaseUserModel): The authenticated row.

        Returns:
            bool: ``True`` to require the TOTP step.
        """
        return (
            isinstance(principal, MFAMixin)
            and bool(principal.totp_secret)
            and principal.totp_enabled_at is not None
        )

    def verify_mfa(self, principal: BaseUserModel, code: str) -> bool:
        """Verify ``code`` against the user's persisted TOTP secret.

        Args:
            principal (BaseUserModel): The authenticated row.
            code (str): The submitted authenticator code.

        Returns:
            bool: ``True`` when the code is valid.

        Raises:
            ImportError: When the ``[mfa]`` extra (``pyotp``) is not
                installed but a user has MFA enabled.
        """
        from tempest_fastapi_sdk.utils.totp import TOTPHelper

        if not isinstance(principal, MFAMixin) or not principal.totp_secret:
            return False
        return TOTPHelper(issuer=self.mfa_issuer).verify(
            principal.totp_secret, code, window=self.mfa_window
        )

    async def claim_mfa_step(
        self,
        session: AsyncSession,
        principal: BaseUserModel,
        code: str,
    ) -> bool:
        """Accept ``code`` once, recording its step in ``totp_last_step``.

        Resolves the 30-second step ``code`` belongs to and stores it with
        one conditional ``UPDATE`` that only matches while the stored step
        is ``NULL`` or older, the same claim
        :class:`~tempest_fastapi_sdk.auth.UserAuthService` uses for
        ``/auth/mfa/verify``. The row count is the verdict, so a replayed
        code, or a stale copy of the row in another session, cannot be
        accepted twice.

        Args:
            session (AsyncSession): The request's DB session. The statement
                is executed but not committed; the caller commits.
            principal (BaseUserModel): The authenticated row.
            code (str): The submitted authenticator code.

        Returns:
            bool: ``True`` when ``code`` matched a step inside the window
            that had not been accepted before, now recorded.

        Raises:
            ImportError: When the ``[mfa]`` extra (``pyotp``) is not
                installed but a user has MFA enabled.
        """
        from tempest_fastapi_sdk.utils.totp import TOTPHelper

        model = self.user_model
        if not isinstance(principal, MFAMixin) or not issubclass(model, MFAMixin):
            return False
        secret = principal.totp_secret
        if not secret:
            return False
        step = TOTPHelper(issuer=self.mfa_issuer).matching_step(
            secret, code, window=self.mfa_window
        )
        if step is None:
            return False
        result = cast(
            "CursorResult[Any]",
            await session.execute(
                update(model)
                .where(
                    model.id == principal.id,
                    or_(
                        model.totp_last_step.is_(None),
                        model.totp_last_step < step,
                    ),
                )
                .values(totp_last_step=step)
            ),
        )
        return int(result.rowcount or 0) == 1

    async def resolve_login_keys(
        self,
        session: AsyncSession,
        keys: set[str],
    ) -> dict[str, str]:
        """Match hashed login throttle keys against stored e-mail addresses.

        Reads only the ``email`` column in batches of 500, each one starting
        after the last address of the previous batch, and stops as soon as
        every requested key has been matched. A key that belongs to no
        account makes it read every address once.

        Args:
            session (AsyncSession): A live DB session.
            keys (set[str]): Login throttle keys to resolve.

        Returns:
            dict[str, str]: Mapping from matched throttle key to its stored
            e-mail address.
        """
        if not keys:
            return {}
        remaining = set(keys)
        resolved: dict[str, str] = {}
        batch_size = 500
        email_column = self.user_model.email
        stmt = select(email_column).order_by(email_column).limit(batch_size)
        page = stmt
        while remaining:
            emails = (await session.execute(page)).scalars().all()
            for email in emails:
                key = login_throttle_key(self.user_model.normalize_email(email))
                if key in remaining:
                    resolved[key] = email
                    remaining.discard(key)
            if len(emails) < batch_size:
                break
            page = stmt.where(email_column > emails[-1])
        return resolved


__all__: list[str] = [
    "AdminAuthBackend",
    "AdminAuthError",
    "UserModelAuthBackend",
]
