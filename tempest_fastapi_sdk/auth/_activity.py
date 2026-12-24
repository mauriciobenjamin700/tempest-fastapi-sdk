"""When each account was last used, written at most once per interval.

Behind ``UserAuthService.current_user_dependency(track_activity=...)``. The
write happens **before** the request session loads the user, in a session of
its own, and that order is the design:

* the request holds no connection while it asks the pool for a second one,
  so a burst of first requests cannot exhaust the pool against itself;
* on SQLite a second connection that commits after the request started
  reading makes the request's own write fail with ``database is locked``;
* the user is loaded afterwards, so the instance the route gets already
  carries the new value and nothing has to be expired or refreshed.

Knowing without a query whether the stored value is still fresh is what the
in-process memory is for; the ``WHERE`` of the ``UPDATE`` decides between
processes.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import ColumnElement, CursorResult, or_, update

from tempest_fastapi_sdk.db.mixins import LastActiveMixin, SoftDeleteMixin
from tempest_fastapi_sdk.utils.datetime import to_utc, utcnow
from tempest_fastapi_sdk.utils.token_types import token_actor

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import InstrumentedAttribute

    from tempest_fastapi_sdk.db.connection import AsyncDatabaseManager
    from tempest_fastapi_sdk.db.user_model import BaseUserModel

logger: logging.Logger = logging.getLogger("tempest_fastapi_sdk.auth.activity")

WRITE_TIMEOUT_SECONDS: float = 2.0
"""How long the request waits for the write before going on without it."""

RETRY_SECONDS: float = 30.0
"""Pause before an account whose write failed, or matched no row, is tried
again; the tracking interval itself when that is shorter."""

MAX_REMEMBERED: int = 10_000
"""Accounts remembered per process. The oldest leaves first, and costs one
more ``UPDATE``, which matches no row while the stored value is fresh."""


class ActivityTracker:
    """Stamp ``last_active_at`` of the accounts that use the application."""

    def __init__(
        self,
        db: AsyncDatabaseManager,
        user_model: type[BaseUserModel],
        interval: timedelta,
        *,
        require_live: bool,
    ) -> None:
        """Validate the tracking and prepare its statement.

        Args:
            db (AsyncDatabaseManager): Where the writes get their session.
            user_model (type[BaseUserModel]): The user table; it needs
                :class:`~tempest_fastapi_sdk.db.LastActiveMixin`.
            interval (timedelta): How old the stored value has to be before
                it is written again.
            require_live (bool): Leave out accounts that are deactivated or
                soft-deleted, for a route that refuses them.

        Raises:
            ValueError: When ``interval`` is not positive.
            RuntimeError: When the model has no ``last_active_at`` column.
        """
        if interval.total_seconds() <= 0:
            raise ValueError(
                f"track_activity must be a positive timedelta, got {interval!r}."
            )
        if not issubclass(user_model, LastActiveMixin):
            raise RuntimeError(
                f"track_activity needs a last_active_at column on "
                f"{user_model.__name__}: mix LastActiveMixin into it "
                "(from tempest_fastapi_sdk.db import LastActiveMixin) and "
                "create the migration."
            )
        self._db: AsyncDatabaseManager = db
        self._model: type[BaseUserModel] = user_model
        self._interval: timedelta = interval
        self._column: InstrumentedAttribute[datetime | None] = user_model.last_active_at
        self._served: list[ColumnElement[bool]] = []
        if require_live:
            self._served.append(user_model.is_active.is_(True))
            if issubclass(user_model, SoftDeleteMixin):
                self._served.append(user_model.deleted_at.is_(None))
        self._quiet_until: OrderedDict[UUID, datetime] = OrderedDict()

    def __len__(self) -> int:
        """Return how many accounts this process remembers.

        Returns:
            int: The number of accounts.
        """
        return len(self._quiet_until)

    async def record(
        self, payload: Mapping[str, Any], session: AsyncSession | None
    ) -> None:
        """Stamp the account of a verified token, when it is due.

        Never raises: a failure is logged and the account is tried again
        after :data:`RETRY_SECONDS`. A session the admin opened to
        impersonate the user is not the user's activity, and is skipped.

        Args:
            payload (Mapping[str, Any]): The verified claims.
            session (AsyncSession | None): The request session, only to know
                whether its transaction is already open.
        """
        if token_actor(payload) is not None:
            return
        try:
            user_id = UUID(str(payload.get("sub")))
        except ValueError:
            return
        now = utcnow()
        quiet_until = self._quiet_until.get(user_id)
        if quiet_until is not None and quiet_until > now:
            return
        self._hold(user_id, now + self._interval)
        if self._db.is_sqlite and session is not None and session.in_transaction():
            logger.warning(
                "Activity of user %s was not recorded: another dependency "
                "opened the request transaction first, and on SQLite a second "
                "connection writing now would lock the request out. Resolve "
                "the current user before it.",
                user_id,
            )
            written = False
        else:
            written = await self._write(user_id, now)
        if not written:
            pause = min(self._interval, timedelta(seconds=RETRY_SECONDS))
            self._hold(user_id, now + pause)

    def observe(self, user: BaseUserModel) -> None:
        """Remember what the loaded row says, to skip a write that is not due.

        The value is normalized because a service that already had the
        column may keep it as ``TIMESTAMP WITHOUT TIME ZONE``, read back
        naive.

        Args:
            user (BaseUserModel): The user the request session just loaded.
        """
        if not isinstance(user, LastActiveMixin) or user.last_active_at is None:
            return
        fresh_until = to_utc(user.last_active_at) + self._interval
        known = self._quiet_until.get(user.id)
        if known is None or known < fresh_until:
            self._hold(user.id, fresh_until)

    def _hold(self, user_id: UUID, until: datetime) -> None:
        """Skip the account until ``until``, forgetting the oldest one if full.

        Set before the write is awaited, so concurrent requests of the same
        account do not each send one.

        Args:
            user_id (UUID): The account.
            until (datetime): When it is due again.
        """
        self._quiet_until[user_id] = until
        self._quiet_until.move_to_end(user_id)
        while len(self._quiet_until) > MAX_REMEMBERED:
            self._quiet_until.popitem(last=False)

    async def _write(self, user_id: UUID, now: datetime) -> bool:
        """Run the conditional ``UPDATE`` in its own session.

        ``updated_at`` is set to itself, which keeps its ``onupdate`` from
        firing: using the account is not editing it.

        Args:
            user_id (UUID): The account.
            now (datetime): The value to store.

        Returns:
            bool: Whether the row was written. ``False`` when it was fresh,
            gone or not served, and when the write failed.
        """
        statement = (
            update(self._model)
            .where(
                self._model.id == user_id,
                or_(self._column.is_(None), self._column <= now - self._interval),
                *self._served,
            )
            .values(
                {
                    self._column: now,
                    self._model.updated_at: self._model.updated_at,
                }
            )
            .execution_options(synchronize_session=False)
        )
        try:
            async with (
                asyncio.timeout(WRITE_TIMEOUT_SECONDS),
                self._db.get_session_context() as session,
            ):
                result = await session.execute(statement)
                return isinstance(result, CursorResult) and result.rowcount > 0
        except Exception:
            logger.warning(
                "Could not record the activity of user %s; the request goes on",
                user_id,
                exc_info=True,
            )
            return False


__all__: list[str] = [
    "MAX_REMEMBERED",
    "RETRY_SECONDS",
    "WRITE_TIMEOUT_SECONDS",
    "ActivityTracker",
]
