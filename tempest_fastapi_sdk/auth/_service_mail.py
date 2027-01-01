"""Single-use tokens and transactional mail of :class:`UserAuthService`.

Split out of ``auth/service.py`` (#1064):
:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk.auth._service_core import (
    _LOGGER,
    AuthServiceCore,
)
from tempest_fastapi_sdk.auth.locale import (
    auth_email_message,
    format_expires_at,
    resolve_locale,
    stamp_locale,
)
from tempest_fastapi_sdk.db.user_token_model import (
    BaseUserTokenModel,
    UserTokenPurposeEnum,
)
from tempest_fastapi_sdk.exceptions import (
    EmailDeliveryException,
    IntegrationDisabledException,
    NotFoundException,
)
from tempest_fastapi_sdk.settings.base import in_production
from tempest_fastapi_sdk.utils.datetime import utcnow
from tempest_fastapi_sdk.utils.opaque_token import (
    generate_opaque_token,
    hash_opaque_token,
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Coroutine,
    )
    from typing import Any

    from tempest_fastapi_sdk.db.user_model import BaseUserModel

CREDENTIAL_CHANGE_SPENT_PURPOSES: Final[tuple[UserTokenPurposeEnum, ...]] = (
    UserTokenPurposeEnum.PASSWORD_RESET,
    UserTokenPurposeEnum.EMAIL_CHANGE,
)
"""Links a password change or an MFA reset spends: the ones that recover
the account (set the password, move the address)."""

EMAIL_CHANGE_SPENT_PURPOSES: Final[tuple[UserTokenPurposeEnum, ...]] = (
    UserTokenPurposeEnum.PASSWORD_RESET,
    UserTokenPurposeEnum.EMAIL_CHANGE,
    UserTokenPurposeEnum.EMAIL_VERIFICATION,
)
"""Links a confirmed address move spends: the recovery links plus the
verification links that went to the previous address."""


class AuthMailFlows(AuthServiceCore):
    """Single-use tokens and transactional mail of :class:`UserAuthService`.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    async def _issue_token(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        purpose: UserTokenPurposeEnum,
        ttl_seconds: int,
        url_template: str,
        payload: str | None = None,
    ) -> tuple[str, str, datetime]:
        """Persist a fresh token row, return ``(plain, url, expires_at)``.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user_id (UUID): The user the token authorizes.
            purpose (UserTokenPurposeEnum): What the token authorizes.
            ttl_seconds (int): Token lifetime in seconds.
            url_template (str): URL template with a ``{token}`` slot.
            payload (str | None): Optional flow context stored on the
                row (e.g. the pending new email for ``EMAIL_CHANGE``).

        Returns:
            tuple[str, str, datetime]: The plaintext token (surfaced
            exactly once), the rendered URL, and the expiry.
        """
        plain, digest, url, expires_at = self._mint_token(
            ttl_seconds=ttl_seconds,
            url_template=url_template,
        )
        await self._store_token(
            session,
            user_id=user_id,
            purpose=purpose,
            digest=digest,
            expires_at=expires_at,
            payload=payload,
        )
        return plain, url, expires_at

    def _mint_token(
        self,
        *,
        ttl_seconds: int,
        url_template: str,
    ) -> tuple[str, str, str, datetime]:
        """Generate a token in memory, without touching the database.

        Args:
            ttl_seconds (int): Token lifetime in seconds.
            url_template (str): URL template with a ``{token}`` slot.

        Returns:
            tuple[str, str, str, datetime]: The plaintext token, its
            digest (what :meth:`_store_token` persists), the rendered URL
            and the expiry.
        """
        plain, digest = generate_opaque_token(48)
        expires_at = utcnow() + timedelta(seconds=ttl_seconds)
        return plain, digest, url_template.replace("{token}", plain), expires_at

    async def _store_token(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        purpose: UserTokenPurposeEnum,
        digest: str,
        expires_at: datetime,
        payload: str | None = None,
    ) -> None:
        """Persist a minted token, superseding the pending ones first.

        Args:
            session (AsyncSession): Active SQLAlchemy session. Flushed,
                not committed.
            user_id (UUID): The user the token authorizes.
            purpose (UserTokenPurposeEnum): What the token authorizes.
            digest (str): The digest :meth:`_mint_token` returned.
            expires_at (datetime): The expiry :meth:`_mint_token` returned.
            payload (str | None): Optional flow context stored on the row.
        """
        if self.auth_settings.AUTH_SINGLE_ACTIVE_TOKEN:
            await self._burn_pending_tokens(session, user_id=user_id, purpose=purpose)
        record = self.token_model(
            user_id=user_id,
            token_hash=digest,
            purpose=purpose.value,
            expires_at=expires_at,
            payload=payload,
        )
        session.add(record)
        await session.flush()

    async def _issue_token_after_mail(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
        purpose: UserTokenPurposeEnum,
        ttl_seconds: int,
        url_template: str,
        mail: Callable[
            [BaseUserModel, tuple[str, str, datetime]], Coroutine[Any, Any, None]
        ],
        payload: str | None = None,
    ) -> tuple[str, str, datetime] | None:
        """Mail a link first and persist its token only once it went out.

        The issuing path of the flows that answer the same for a known and
        an unknown address (:meth:`request_activation`,
        :meth:`request_password_reset`). There a failed send must not
        change the response — ``503`` for a real account against ``202``
        for a stranger would tell which addresses are registered — so the
        :class:`~tempest_fastapi_sdk.exceptions.EmailDeliveryException` is
        caught, logged at ``ERROR`` with the flow only (never the address)
        and turned into ``None``, the same value an unknown address
        produces.

        The order is what keeps that failure free of writes: the token is
        generated in memory, mailed, and only then stored — superseding
        the pending ones. A send that fails therefore leaves the database
        as it was, the previous link included, with no savepoint and no
        rollback of the caller's transaction. A store that fails after the
        mail went out leaves a link that answers ``invalid token``, the
        same outcome as a commit that fails after the send in the other
        flows.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The account the link is for.
            purpose (UserTokenPurposeEnum): What the token authorizes.
            ttl_seconds (int): Token lifetime in seconds.
            url_template (str): URL template with a ``{token}`` slot.
            mail (Callable[[BaseUserModel, tuple[str, str, datetime]],
                Coroutine[Any, Any, None]]): The ``_maybe_send_*`` method
                that renders and sends the link.
            payload (str | None): Optional flow context stored on the
                row, as in :meth:`_issue_token`.

        Returns:
            tuple[str, str, datetime] | None: ``(plain, url, expires_at)``
            of the stored token, or ``None`` when the mail could not go
            out and nothing was stored.
        """
        plain, digest, url, expires_at = self._mint_token(
            ttl_seconds=ttl_seconds,
            url_template=url_template,
        )
        try:
            await mail(user, (plain, url, expires_at))
        except EmailDeliveryException:
            _LOGGER.error(
                "Auth %s link could not be mailed; answered like an unknown "
                "address and stored no token",
                purpose.value,
                extra={"auth_flow": purpose.value},
            )
            return None
        await self._store_token(
            session,
            user_id=user.id,
            purpose=purpose,
            digest=digest,
            expires_at=expires_at,
            payload=payload,
        )
        return plain, url, expires_at

    async def _burn_pending_tokens(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        purpose: UserTokenPurposeEnum,
    ) -> None:
        """Spend every unused token of ``purpose`` belonging to ``user_id``.

        Called by :meth:`_issue_token` before inserting the new row, so
        **only the most recent link opens the account** — the property
        every mainstream provider applies, and the one whose absence
        makes the user's own correct reaction useless.

        The scenario it closes: an attacker requests a password reset
        for a victim. The victim gets a recovery email they did not ask
        for, gets suspicious, and resets the password themselves. That
        is exactly the right response, and without this it does not
        close the window — the attacker's token stays valid until
        ``AUTH_PASSWORD_RESET_TTL_SECONDS``, so a token leaked through
        any side channel (a proxy log, a browser extension, a forwarded
        email, a shared device) still resets the password *after* the
        victim considered the incident handled.

        Applied to every purpose rather than to password reset alone:
        a pending email change to an address the attacker controls has
        the same shape, and so does an activation link. Marking a token
        ``used_at`` rather than deleting it keeps the row for audit and
        reuses the check :meth:`_lookup_token` already performs.

        Expired rows are marked too. Filtering them out would buy a
        clock comparison in SQL to avoid writing to rows that are
        already dead.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The
                statement is executed but not committed — the caller
                owns the transaction, so the burn and the new token land
                together or not at all.
            user_id (UUID): Owner of the tokens to spend.
            purpose (UserTokenPurposeEnum): Which flow's tokens to spend.
                Only the same purpose is touched: requesting a password
                reset does not invalidate a pending email change.
        """
        await session.execute(
            update(self.token_model)
            .where(
                self.token_model.user_id == user_id,
                self.token_model.purpose == purpose.value,
                self.token_model.used_at.is_(None),
            )
            .values(used_at=utcnow())
        )

    async def _spend_recovery_links(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        purposes: tuple[UserTokenPurposeEnum, ...],
    ) -> None:
        """Spend the user's pending links of ``purposes`` after a recovery.

        :meth:`_burn_pending_tokens` supersedes links of the purpose being
        issued only, so a transition that ends a compromise — a password
        reset, a password change, an address move, an MFA reset — left the
        links of the *other* flows alive. An email change started by
        whoever once knew the password still moved the account after the
        owner reset it, and a reset link mailed to the previous address
        still set the password after the owner moved the account away.
        The transitions call this in the same transaction as the change,
        so the change and the spend land together.

        A no-op when ``AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS`` is off, and
        when ``token_model`` is the abstract
        :class:`~tempest_fastapi_sdk.db.BaseUserTokenModel` with no table —
        the service the ``tempest user`` CLI builds for ``set-password`` and
        ``mfa-reset`` has no link table to spend.

        Args:
            session (AsyncSession): Active SQLAlchemy session. Executed,
                not committed.
            user_id (UUID): Owner of the links to spend.
            purposes (tuple[UserTokenPurposeEnum, ...]): The flows whose
                unused links stop working.
        """
        if not self.auth_settings.AUTH_CREDENTIAL_CHANGE_SPENDS_LINKS:
            return
        if getattr(self.token_model, "__table__", None) is None:
            return
        await session.execute(
            update(self.token_model)
            .where(
                self.token_model.user_id == user_id,
                self.token_model.purpose.in_([purpose.value for purpose in purposes]),
                self.token_model.used_at.is_(None),
            )
            .values(used_at=utcnow())
        )

    async def _consume_token(
        self,
        session: AsyncSession,
        *,
        token: str,
        purpose: UserTokenPurposeEnum,
    ) -> BaseUserTokenModel:
        """Spend a single-use token in one conditional statement.

        The redemption is one ``UPDATE ... SET used_at = now WHERE
        token_hash = :h AND purpose = :p AND used_at IS NULL AND
        expires_at > now RETURNING *``. The database decides who wins:
        two concurrent redemptions of the same link both issue it, and
        only one finds ``used_at`` still empty. Reading the row first and
        writing ``used_at`` afterwards — the shape this replaces — let
        both requests see ``used_at IS NULL`` before either wrote it, so
        a password reset applied twice and an email change confirmed
        twice.

        When no row comes back, :meth:`_lookup_token` runs to name the
        reason (not recognized, already used, expired). That read only
        picks the error message; it never decides the redemption.

        ``RETURNING`` needs PostgreSQL, or SQLite 3.35 or newer.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The
                statement is executed but not committed.
            token (str): Plaintext token.
            purpose (UserTokenPurposeEnum): Expected token purpose.

        Returns:
            BaseUserTokenModel: The token record, with ``used_at`` set.

        Raises:
            InvalidTokenException: When the token is unknown, already
                used, or expired — including when a concurrent
                redemption spent it first.
        """
        now = utcnow()
        result = await session.execute(
            update(self.token_model)
            .where(
                self.token_model.token_hash == hash_opaque_token(token),
                self.token_model.purpose == purpose.value,
                self.token_model.used_at.is_(None),
                self.token_model.expires_at > now,
            )
            .values(used_at=now)
            .returning(self.token_model)
        )
        record: BaseUserTokenModel | None = result.scalar_one_or_none()
        if record is not None:
            return record
        await self._lookup_token(session, token=token, purpose=purpose)
        raise self.exceptions.invalid_token(message="token is no longer valid")

    async def peek_token(
        self,
        session: AsyncSession,
        *,
        token: str,
        purpose: UserTokenPurposeEnum,
    ) -> tuple[BaseUserTokenModel, BaseUserModel]:
        """Validate a token + load its user **without** consuming it.

        Mirrors :meth:`_consume_token` (raises on
        invalid/expired/already-used tokens) but leaves
        ``used_at`` untouched — used by ``GET`` endpoints in
        backend-only mode that need to render a page (e.g. the
        password-reset form) before the user actually submits.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token.
            purpose (UserTokenPurposeEnum): Expected token purpose.

        Returns:
            tuple[BaseUserTokenModel, BaseUserModel]: The token
            record and its associated user.

        Raises:
            InvalidTokenException: On unknown / already-used /
                expired tokens.
            NotFoundException: When the token references a user
                that no longer exists.
        """
        record = await self._lookup_token(session, token=token, purpose=purpose)
        user: BaseUserModel | None = await session.get(self.user_model, record.user_id)
        if user is None:
            raise NotFoundException(message="user not found")
        return record, user

    async def _lookup_token(
        self,
        session: AsyncSession,
        *,
        token: str,
        purpose: UserTokenPurposeEnum,
    ) -> BaseUserTokenModel:
        """Find a token record and run the validity checks, read-only.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            token (str): Plaintext token.
            purpose (UserTokenPurposeEnum): Expected token purpose.

        Returns:
            BaseUserTokenModel: The valid, unused token record.

        Raises:
            InvalidTokenException: When the token is unknown, already
                used, or expired.
        """
        digest = hash_opaque_token(token)
        result = await session.execute(
            select(self.token_model).where(
                self.token_model.token_hash == digest,
                self.token_model.purpose == purpose.value,
            )
        )
        record: BaseUserTokenModel | None = result.scalar_one_or_none()
        if record is None:
            raise self.exceptions.invalid_token(message="token not recognized")
        if record.used_at is not None:
            raise self.exceptions.invalid_token(message="token already used")
        now = utcnow().replace(tzinfo=None)
        expires_at = (
            record.expires_at.replace(tzinfo=None)
            if record.expires_at.tzinfo is not None
            else record.expires_at
        )
        if expires_at < now:
            raise self.exceptions.invalid_token(message="token expired")
        return record

    def require_mail_delivery(self, *, carries_token: bool = True) -> None:
        """Refuse an operation whose e-mail could never go out.

        The flows that hand a link by e-mail (signup without
        ``AUTH_AUTO_ACTIVATE``, activation re-send, password reset, e-mail
        change and verification, e-mail recovery) call this **before**
        reading or writing anything. With the e-mail integration switched
        off (an :class:`EmailUtils` built with ``enabled=False``, which is
        what ``EmailUtils(**settings.email_kwargs())`` gives under
        ``EMAIL_ENABLED=false``) the request is answered ``503
        INTEGRATION_DISABLED`` and nothing is created: an account whose
        activation link can never arrive is never inserted, and a reset
        request never mints a token nobody receives.

        Nothing is refused here when no mail would be sent anyway — no
        ``EmailUtils`` wired, or ``AUTH_RETURN_TOKEN_IN_RESPONSE`` on for
        a flow whose link travels in the response. A mailer without an
        ``enabled`` attribute (a test double written before the flag
        existed) counts as enabled. A service with no ``EmailUtils`` and
        the flag off answers as if the mail had gone out, never with the
        link, and :meth:`_mails_link` logs that it went nowhere.

        The check runs before the account lookup, so a refused reset
        answers the same for a known and an unknown address.

        Unless ``ENV`` is ``development`` or ``test`` (read from
        ``auth_settings`` when it composes
        :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings`, from the
        ``ENV`` environment variable otherwise; unset counts as production),
        a flow carrying a link is refused the same way whenever the link
        would not travel by mail — no ``EmailUtils`` wired, so nobody would
        ever receive it, or ``AUTH_RETURN_TOKEN_IN_RESPONSE`` on, which
        hands a reset or activation link to whoever typed the address. The
        production guard refuses the flag at boot; this covers the missing
        mailer, which is a constructor argument no settings guard can see.

        Args:
            carries_token (bool): ``True`` (default) for a mail carrying a
                link, which ``AUTH_RETURN_TOKEN_IN_RESPONSE`` replaces by
                the response body. ``False`` for the security notice to
                the old address after an e-mail change, which that flag
                does not cover.

        Raises:
            IntegrationDisabledException: When the wired mailer is
                disabled and the operation would need it, or outside
                ``development``/``test`` (``ENV`` unset included) when the
                link would not travel by mail.
        """
        if carries_token and self._production_link_is_not_mailed():
            raise IntegrationDisabledException("email")
        if self.email is None or getattr(self.email, "enabled", True):
            return
        if carries_token and self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return
        raise IntegrationDisabledException("email")

    def _production_link_is_not_mailed(self) -> bool:
        """Tell whether production would mint a link that no mail carries.

        The environment is read from ``auth_settings.ENV`` when the
        settings compose :class:`~tempest_fastapi_sdk.settings.EnvironmentSettings`,
        and from the ``ENV`` environment variable otherwise. Neither set
        counts as production: a host that forgot ``ENV`` must not hand a
        reset link to whoever typed the address. Settings whose
        ``is_production()`` is true count as production whatever ``ENV`` says.

        Returns:
            bool: ``True`` when the environment is not ``development`` or
            ``test`` and the link would not be mailed — no ``EmailUtils``
            wired, or ``AUTH_RETURN_TOKEN_IN_RESPONSE`` on.
        """
        environment = getattr(self.auth_settings, "ENV", None) or os.environ.get("ENV")
        if environment in {"development", "test"} and not in_production(
            self.auth_settings
        ):
            return False
        return self.email is None or self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE

    async def _send_email(
        self,
        kind: str,
        to: str,
        *,
        subject: str,
        body: str,
        html: str,
    ) -> None:
        """Send one auth email now, or after the response when opted in.

        With ``AUTH_SEND_EMAILS_IN_BACKGROUND`` on and a request served by
        :func:`~tempest_fastapi_sdk.auth.make_auth_router` in progress, the
        send goes to the request's ``BackgroundTasks``
        (:mod:`tempest_fastapi_sdk.auth.email_delivery`): the response does
        not wait for SMTP, and a failure is logged instead of answering
        ``503 EMAIL_UNAVAILABLE``. Otherwise — the default, or a call from
        outside a request — the send is awaited and a failure raises, as
        before (#644).

        Args:
            kind (str): Which email, for the failure log.
            to (str): The recipient.
            subject (str): The subject line.
            body (str): The plain-text body.
            html (str): The rendered HTML body.

        Raises:
            EmailDeliveryException: When sent inline and the server
                refuses the message (``503 EMAIL_UNAVAILABLE``).
        """
        from tempest_fastapi_sdk.auth.email_delivery import (
            current_background_tasks,
            send_and_log,
        )

        if self.email is None:
            return
        email = self.email
        background = (
            current_background_tasks()
            if self.auth_settings.AUTH_SEND_EMAILS_IN_BACKGROUND
            else None
        )
        if background is None:
            await email.send(to, subject=subject, body=body, html=html)
            return

        async def deliver() -> None:
            await email.send(to, subject=subject, body=body, html=html)

        background.add_task(send_and_log, deliver, recipient=to, kind=kind)

    def _render_email(
        self,
        template_name: str,
        context: dict[str, Any],
        *,
        locale: str,
    ) -> str:
        """Render an auth email with the brand settings in its context.

        The bundled templates extend ``_email_layout.html``, which reads
        ``brand``: the header name or logo, the button color, the text
        color that reads on it and a link color that reads on the white
        card (:func:`~tempest_fastapi_sdk.utils.color.is_light` picks both:
        a pale brand color would vanish as link text), and the footer line,
        all from the ``AUTH_EMAIL_*`` settings. A
        project template that shadows one of them gets the same ``brand``
        and can ignore it.

        Args:
            template_name (str): The template file.
            context (dict[str, Any]): The email's own variables.
            locale (str): The language to render in.

        Returns:
            str: The HTML body.
        """
        from tempest_fastapi_sdk.utils.color import is_light

        assert self.email is not None
        settings = self.auth_settings
        color = settings.AUTH_EMAIL_BRAND_COLOR
        light = is_light(color)
        brand = {
            "name": settings.AUTH_EMAIL_BRAND_NAME,
            "color": color,
            "text_color": "#0f172a" if light else "#ffffff",
            "link_color": "#1f2937" if light else color,
            "logo_url": settings.AUTH_EMAIL_BRAND_LOGO_URL,
            "footer": settings.AUTH_EMAIL_FOOTER_TEXT,
        }
        rendered: str = self.email.render_template(
            template_name,
            {**context, "brand": brand},
            locale=locale,
        )
        return rendered

    def _mails_link(self, kind: str) -> bool:
        """Tell whether a link goes out by mail, warning when it goes nowhere.

        ``AUTH_RETURN_TOKEN_IN_RESPONSE`` is the only thing that puts a link
        in the response. Without it and without an ``EmailUtils`` the caller
        is answered as if the mail had gone out — so the response tells
        nothing about the account — and the operator learns from this
        warning that nobody received the link. The record names the flow
        only: never the token, the URL or the address.

        Args:
            kind (str): Which link, for the log.

        Returns:
            bool: ``True`` when the caller must render and send the mail.
        """
        if self.auth_settings.AUTH_RETURN_TOKEN_IN_RESPONSE:
            return False
        if self.email is None:
            _LOGGER.warning(
                "Auth %s link was not delivered: no EmailUtils on "
                "UserAuthService. Pass email=EmailUtils(...), or set "
                "AUTH_RETURN_TOKEN_IN_RESPONSE=true in development to get the "
                "link in the response",
                kind,
                extra={"auth_flow": kind},
            )
            return False
        return True

    async def _maybe_send_activation_email(
        self,
        user: BaseUserModel,
        token_bundle: tuple[str, str, datetime],
    ) -> None:
        """Render + send the activation email when EmailUtils is wired.

        The language comes from :func:`resolve_locale`, so the user's
        stored ``locale`` wins over ``AUTH_DEFAULT_LOCALE``, and the link
        carries the choice forward as ``?lang=`` (unless
        ``AUTH_STAMP_LOCALE_IN_LINK`` is off) so the page it opens cannot
        answer in a different language.
        """
        if not self._mails_link("activation"):
            return
        _plain, url, expires_at = token_bundle
        locale = resolve_locale(
            user=user,
            default=self.auth_settings.AUTH_DEFAULT_LOCALE,
        )
        if self.auth_settings.AUTH_STAMP_LOCALE_IN_LINK:
            url = stamp_locale(url, locale)
        html = self._render_email(
            self.auth_settings.AUTH_ACTIVATION_TEMPLATE,
            {
                "user": user,
                "activation_url": url,
                "expires_at": expires_at,
                "expires_at_str": format_expires_at(expires_at, locale),
            },
            locale=locale,
        )
        await self._send_email(
            "activation",
            user.email,
            subject=auth_email_message(locale, "activation_subject"),
            body=auth_email_message(locale, "activation_body").format(url=url),
            html=html,
        )

    async def _maybe_send_password_reset_email(
        self,
        user: BaseUserModel,
        token_bundle: tuple[str, str, datetime],
    ) -> None:
        """Render + send the reset email when EmailUtils is wired.

        Same locale resolution as the activation email: stored user
        preference first, the emailed link stamped with the result.
        """
        if not self._mails_link("password_reset"):
            return
        _plain, url, expires_at = token_bundle
        locale = resolve_locale(
            user=user,
            default=self.auth_settings.AUTH_DEFAULT_LOCALE,
        )
        if self.auth_settings.AUTH_STAMP_LOCALE_IN_LINK:
            url = stamp_locale(url, locale)
        html = self._render_email(
            self.auth_settings.AUTH_PASSWORD_RESET_TEMPLATE,
            {
                "user": user,
                "reset_url": url,
                "expires_at": expires_at,
                "expires_at_str": format_expires_at(expires_at, locale),
            },
            locale=locale,
        )
        await self._send_email(
            "password_reset",
            user.email,
            subject=auth_email_message(locale, "password_reset_subject"),
            body=auth_email_message(locale, "password_reset_body").format(url=url),
            html=html,
        )

    async def _maybe_send_email_change_email(
        self,
        user: BaseUserModel,
        new_email: str,
        token_bundle: tuple[str, str, datetime],
    ) -> None:
        """Send the confirmation email to the NEW address when wired.

        Localized from the user's stored preference, with the link
        stamped so the confirmation page matches this email.
        """
        if not self._mails_link("email_change"):
            return
        _plain, url, expires_at = token_bundle
        locale = resolve_locale(
            user=user,
            default=self.auth_settings.AUTH_DEFAULT_LOCALE,
        )
        if self.auth_settings.AUTH_STAMP_LOCALE_IN_LINK:
            url = stamp_locale(url, locale)
        html = self._render_email(
            self.auth_settings.AUTH_EMAIL_CHANGE_TEMPLATE,
            {
                "user": user,
                "new_email": new_email,
                "confirm_url": url,
                "expires_at": expires_at,
                "expires_at_str": format_expires_at(expires_at, locale),
            },
            locale=locale,
        )
        await self._send_email(
            "email_change",
            new_email,
            subject=auth_email_message(locale, "email_change_subject"),
            body=auth_email_message(locale, "email_change_body").format(url=url),
            html=html,
        )

    async def _mail_verification_link(
        self, session: AsyncSession, user: BaseUserModel
    ) -> tuple[str, str, datetime] | None:
        """Mail a verification link to an account nobody is signed in to.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            user (BaseUserModel): The account the link is for.

        Returns:
            tuple[str, str, datetime] | None: As in
            :meth:`_issue_token_after_mail`.
        """
        return await self._issue_token_after_mail(
            session,
            user=user,
            purpose=UserTokenPurposeEnum.EMAIL_VERIFICATION,
            ttl_seconds=self.auth_settings.AUTH_EMAIL_VERIFICATION_TTL_SECONDS,
            url_template=self.auth_settings.AUTH_EMAIL_VERIFICATION_URL_TEMPLATE,
            mail=self._maybe_send_email_verification_email,
            payload=self._mailed_address(user),
        )

    async def _maybe_send_email_verification_email(
        self,
        user: BaseUserModel,
        token_bundle: tuple[str, str, datetime],
    ) -> None:
        """Send the re-verification email to the current address when wired.

        Localized from the user's stored preference, with the link
        stamped so the verification page matches this email.
        """
        if not self._mails_link("email_verification"):
            return
        _plain, url, expires_at = token_bundle
        locale = resolve_locale(
            user=user,
            default=self.auth_settings.AUTH_DEFAULT_LOCALE,
        )
        if self.auth_settings.AUTH_STAMP_LOCALE_IN_LINK:
            url = stamp_locale(url, locale)
        html = self._render_email(
            self.auth_settings.AUTH_EMAIL_VERIFICATION_TEMPLATE,
            {
                "user": user,
                "verify_url": url,
                "expires_at": expires_at,
                "expires_at_str": format_expires_at(expires_at, locale),
            },
            locale=locale,
        )
        await self._send_email(
            "email_verification",
            user.email,
            subject=auth_email_message(locale, "email_verification_subject"),
            body=auth_email_message(locale, "email_verification_body").format(url=url),
            html=html,
        )

    async def _maybe_send_email_changed_notice(
        self,
        user: BaseUserModel,
        old_email: str,
        new_email: str,
    ) -> None:
        """Alert the OLD address after a confirmed change when configured.

        Skipped when ``EmailUtils`` is not wired or
        ``AUTH_EMAIL_CHANGE_NOTIFY_OLD`` is off. Unlike the token emails
        this is not gated by ``AUTH_RETURN_TOKEN_IN_RESPONSE`` — it
        carries no token, only a security notice. Nothing to stamp for
        the same reason: the notice has no link.
        """
        if self.email is None or not self.auth_settings.AUTH_EMAIL_CHANGE_NOTIFY_OLD:
            return
        locale = resolve_locale(
            user=user,
            default=self.auth_settings.AUTH_DEFAULT_LOCALE,
        )
        html = self._render_email(
            self.auth_settings.AUTH_EMAIL_CHANGED_NOTICE_TEMPLATE,
            {
                "user": user,
                "old_email": old_email,
                "new_email": new_email,
            },
            locale=locale,
        )
        await self._send_email(
            "email_changed_notice",
            old_email,
            subject=auth_email_message(locale, "email_changed_notice_subject"),
            body=auth_email_message(locale, "email_changed_notice_body").format(
                new_email=new_email,
            ),
            html=html,
        )
