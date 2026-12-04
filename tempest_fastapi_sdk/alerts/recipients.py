"""Where the alert recipients come from: the ``.env`` or the user table."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from sqlalchemy import select

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from tempest_fastapi_sdk.alerts.protocols import AlertRecipientsProvider
    from tempest_fastapi_sdk.db.user_model import BaseUserModel


def static_recipients(emails: Sequence[str]) -> AlertRecipientsProvider:
    """Recipients fixed at boot, typically ``ALERT_EMAILS``.

    Blank entries are dropped and duplicates collapse, keeping the first
    spelling, so a trailing comma in the ``.env`` costs nothing.

    Args:
        emails (Sequence[str]): The addresses.

    Returns:
        AlertRecipientsProvider: A provider that always answers them.
    """
    fixed: list[str] = list(
        dict.fromkeys(email.strip() for email in emails if email.strip())
    )

    async def _provide() -> Sequence[str]:
        """Return the fixed list.

        Returns:
            Sequence[str]: The configured addresses.
        """
        return list(fixed)

    return _provide


def admin_recipients(
    session_factory: async_sessionmaker[AsyncSession],
    user_model: type[BaseUserModel],
    *,
    extra: Sequence[str] = (),
) -> AlertRecipientsProvider:
    """Recipients read from the user table: every active admin.

    Queried once per **delivery**, after deduplication, so a burst of
    errors costs one ``SELECT`` per e-mail and a newly promoted admin
    starts receiving without a restart. Opens its own session: the alert
    runs after the response, when the request's session is gone — or
    rolled back.

    Args:
        session_factory (async_sessionmaker[AsyncSession]): Opens the
            session the query runs in.
        user_model (type[BaseUserModel]): The project's concrete user
            model.
        extra (Sequence[str]): Addresses added to the admins, typically
            ``ALERT_EMAILS`` (an on-call inbox nobody logs in with).

    Returns:
        AlertRecipientsProvider: A provider answering the active admins'
        e-mails plus ``extra``, without duplicates.
    """
    fixed = static_recipients(extra)

    async def _provide() -> Sequence[str]:
        """Read the active admins.

        Returns:
            Sequence[str]: Their e-mails, then ``extra``.
        """
        statement = (
            select(user_model.email)
            .where(user_model.is_admin.is_(True), user_model.is_active.is_(True))
            .order_by(user_model.email)
        )
        async with session_factory() as session:
            emails = list((await session.execute(statement)).scalars())
        return list(dict.fromkeys([*emails, *await fixed()]))

    return _provide


__all__: list[str] = ["admin_recipients", "static_recipients"]
