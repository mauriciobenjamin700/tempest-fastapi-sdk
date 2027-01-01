"""Confirming the accounts that were left without a proven address.

:class:`~tempest_fastapi_sdk.auth.service.UserAuthService` composes every
layer, each one subclassing the one below it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import and_, exists, or_, select, update

from tempest_fastapi_sdk.auth._service_recovery import AuthRecoveryFlows
from tempest_fastapi_sdk.db._account_state import account_is_live
from tempest_fastapi_sdk.db.mixins import SoftDeleteMixin
from tempest_fastapi_sdk.db.user_token_model import UserTokenPurposeEnum
from tempest_fastapi_sdk.utils.datetime import utcnow

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy import ColumnElement, CursorResult
    from sqlalchemy.ext.asyncio import AsyncSession

    from tempest_fastapi_sdk.db.user_model import BaseUserModel


class AuthVerificationFlows(AuthRecoveryFlows):
    """Verification links sent by the backend, and trust in a legacy base.

    One layer of :class:`~tempest_fastapi_sdk.auth.service.UserAuthService`;
    not meant to be instantiated on its own.
    """

    def _unverified_filters(self) -> list[ColumnElement[bool]]:
        """Return the conditions of a live account with no proven address.

        Returns:
            list[ColumnElement[bool]]: The ``WHERE`` conditions.
        """
        model = self.user_model
        filters: list[ColumnElement[bool]] = [
            model.is_active.is_(True),
            model.email_verified_at.is_(None),
        ]
        if issubclass(model, SoftDeleteMixin):
            filters.append(model.deleted_at.is_(None))
        return filters

    async def list_unverified_users(
        self,
        session: AsyncSession,
        *,
        limit: int,
        after: BaseUserModel | None = None,
    ) -> list[BaseUserModel]:
        """List the accounts a verification link should still be sent to.

        Live accounts without ``email_verified_at``, oldest first. One that
        already holds a verification link that still works (unused, not
        expired and mailed to the current address) is left out, so a batch
        that stopped halfway continues where it was instead of mailing the
        same people again.

        Args:
            session (AsyncSession): Active SQLAlchemy session.
            limit (int): The most accounts to return.
            after (BaseUserModel | None): Continue after this account, so a
                caller moves past one whose link could not be sent.

        Returns:
            list[BaseUserModel]: The accounts, ``[]`` when none is left.
        """
        token = self.token_model
        model = self.user_model
        pending = exists().where(
            token.user_id == model.id,
            token.purpose == UserTokenPurposeEnum.EMAIL_VERIFICATION.value,
            token.used_at.is_(None),
            token.expires_at > utcnow(),
            token.payload == model.email,
        )
        filters = [*self._unverified_filters(), ~pending]
        if after is not None:
            filters.append(
                or_(
                    model.created_at > after.created_at,
                    and_(model.created_at == after.created_at, model.id > after.id),
                )
            )
        result = await session.execute(
            select(model)
            .where(*filters)
            .order_by(model.created_at, model.id)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def send_email_verification(
        self,
        session: AsyncSession,
        *,
        user: BaseUserModel,
    ) -> bool:
        """Mail the verification link without the user being signed in.

        The backend counterpart of :meth:`request_email_verification`, for
        an operator or a batch. Nothing is sent to an account that is
        already verified, that is not live (confirming the link would make
        it active again), or that ``refuses_email_link`` matches.

        Args:
            session (AsyncSession): Active SQLAlchemy session. The token is
                flushed; the caller commits.
            user (BaseUserModel): The account to confirm.

        Returns:
            bool: ``True`` when the link went out. ``False`` when the
            account was skipped, or the server refused the message (logged
            at ``ERROR``, and no token is stored).

        Raises:
            IntegrationDisabledException: When the link would not travel by
                mail — see :meth:`require_mail_delivery`.
            RuntimeError: When confirming the link could not set
                ``email_verified_at``: no ``EmailUtils``,
                ``AUTH_AUTO_ACTIVATE`` or ``AUTH_RETURN_TOKEN_IN_RESPONSE``.
        """
        self.require_mail_delivery()
        if not self._links_prove_mailbox():
            raise RuntimeError(
                "A verification link proves nothing in this configuration: it "
                "needs an EmailUtils, AUTH_AUTO_ACTIVATE=false and "
                "AUTH_RETURN_TOKEN_IN_RESPONSE=false."
            )
        if (
            user.email_verified_at is not None
            or not account_is_live(user)
            or self.email_link_refused(user)
        ):
            return False
        issued = await self._mail_verification_link(session, user)
        return issued is not None

    async def trust_unverified_emails(
        self,
        session: AsyncSession,
        *,
        created_before: datetime,
        allow: bool | None = None,
    ) -> int:
        """Mark existing accounts as verified without any proof.

        For a base that predates ``email_verified_at`` and that the project
        already trusts. It writes the same column a real proof writes, so
        from then on the SDK cannot tell them apart: an address somebody
        registered without owning it becomes verified too, and
        ``AUTH_OAUTH_LINK_BY_VERIFIED_EMAIL`` will link a social login to it.

        Args:
            session (AsyncSession): Active SQLAlchemy session; the caller
                commits.
            created_before (datetime): Only accounts created before this
                moment are marked, so new ones still have to confirm.
            allow (bool | None): Permission for this call. ``None`` reads
                ``AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION``.

        Returns:
            int: How many accounts were marked.

        Raises:
            PermissionError: When neither the argument nor the setting
                allows it.
        """
        allowed = (
            self.auth_settings.AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION
            if allow is None
            else allow
        )
        if not allowed:
            raise PermissionError(
                "Marking e-mails as verified without proof is off. Set "
                "AUTH_ALLOW_UNPROVEN_EMAIL_VERIFICATION=true or pass allow=True."
            )
        result = cast(
            "CursorResult[Any]",
            await session.execute(
                update(self.user_model)
                .where(
                    *self._unverified_filters(),
                    self.user_model.created_at < created_before,
                )
                .values(email_verified_at=utcnow())
                .execution_options(synchronize_session="fetch")
            ),
        )
        return result.rowcount


__all__: list[str] = ["AuthVerificationFlows"]
