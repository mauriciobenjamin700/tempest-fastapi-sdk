"""``current_user_dependency(track_activity=...)`` — the last use of an account (#1202).

``last_login_at`` does not answer it: with refresh tokens somebody uses the
app every day on a login of weeks ago. The write is measured here on the
statements that reach the database, and against the request it rides on: it
must cost one ``UPDATE`` per interval, never commit the request's work, never
expire the loaded user and never turn into the request's failure.

The database is a file on purpose. In-memory SQLite and a file fail
differently when a second connection writes while the request holds a
transaction, and the file is the case where the *request* pays.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import AsyncAdaptedQueuePool, event, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, register_exception_handlers
from tempest_fastapi_sdk.auth import UserAuthService, _activity
from tempest_fastapi_sdk.db import (
    BaseUserModel,
    LastActiveMixin,
    NaiveUtcDateTime,
    SoftDeleteMixin,
    make_user_token_model,
)
from tempest_fastapi_sdk.settings.mixins import AuthSettings, JWTSettings
from tempest_fastapi_sdk.utils import utcnow

EVERY: timedelta = timedelta(minutes=5)
ACTIVITY_LOGGER: str = "tempest_fastapi_sdk.auth.activity"


class _ActivityUser(LastActiveMixin, SoftDeleteMixin, BaseUserModel):
    __tablename__ = "activity_users"


_ActivityUserToken = make_user_token_model(
    user_table="activity_users",
    tablename="activity_user_tokens",
    class_name="_ActivityUserToken",
)


class _NaiveUser(LastActiveMixin, BaseUserModel):
    """A service whose column already existed as ``WITHOUT TIME ZONE``."""

    __tablename__ = "activity_naive_users"

    last_active_at: Mapped[datetime | None] = mapped_column(
        NaiveUtcDateTime, nullable=True, default=None
    )


_NaiveUserToken = make_user_token_model(
    user_table="activity_naive_users",
    tablename="activity_naive_user_tokens",
    class_name="_NaiveUserToken",
)


class _PlainUser(BaseUserModel):
    __tablename__ = "activity_plain_users"


_PlainUserToken = make_user_token_model(
    user_table="activity_plain_users",
    tablename="activity_plain_user_tokens",
    class_name="_PlainUserToken",
)


def make_service(
    db: AsyncDatabaseManager,
    user_model: type[BaseUserModel] = _ActivityUser,
    token_model: Any = _ActivityUserToken,
) -> UserAuthService:
    """Build an auth service over ``db``.

    Args:
        db (AsyncDatabaseManager): The database.
        user_model (type[BaseUserModel]): The user table.
        token_model (Any): Its token table.

    Returns:
        UserAuthService: The service.
    """
    return UserAuthService(
        db=db,
        user_model=user_model,
        token_model=token_model,
        auth_settings=AuthSettings(_env_file=None, AUTH_AUTO_ACTIVATE=True),
        jwt_settings=JWTSettings(_env_file=None, JWT_SECRET="x" * 32),
    )


@dataclass(slots=True)
class Stack:
    """The account, and what reached the database since it was created.

    Attributes:
        db (AsyncDatabaseManager): The database.
        service (UserAuthService): The service under test.
        user (BaseUserModel): The account.
        access (str): A valid access token of it.
        updates (list[str]): Every ``UPDATE`` of the user table, in order.
    """

    db: AsyncDatabaseManager
    service: UserAuthService
    user: BaseUserModel
    access: str
    updates: list[str] = field(default_factory=list)

    async def stored(self) -> _ActivityUser:
        """Read the account's row as committed.

        Returns:
            _ActivityUser: The detached row.
        """
        async with self.db.get_session_context() as session:
            return (await session.execute(select(_ActivityUser))).scalar_one()

    async def edit(self, **values: Any) -> None:
        """Change the row outside the requests under test.

        Args:
            **values (Any): Columns and their new values.
        """
        async with self.db.get_session_context() as session:
            row = (await session.execute(select(_ActivityUser))).scalar_one()
            for name, value in values.items():
                setattr(row, name, value)
        self.updates.clear()


@pytest.fixture
async def stack(tmp_path: Path) -> AsyncIterator[Stack]:
    """Yield one account on a SQLite file."""
    db = AsyncDatabaseManager(
        f"sqlite+aiosqlite:///{tmp_path / 'activity.db'}", sqlite_busy_timeout=0.2
    )
    await db.connect()
    await db.create_tables()
    service = make_service(db)
    async with db.get_session_context() as session:
        user, _ = await service.signup(
            session, email="ana@example.com", password="strong-pass-12-chars"
        )
        access, _ = service.issue_jwt_pair(user)
    built = Stack(db=db, service=service, user=user, access=access)

    @event.listens_for(db.engine.sync_engine, "before_cursor_execute")
    def record(*args: Any) -> None:
        """Keep the updates of the user table.

        Args:
            *args (Any): The event's arguments; the statement is the third.
        """
        if args[2].startswith("UPDATE activity_users"):
            built.updates.append(args[2])

    try:
        yield built
    finally:
        await db.disconnect()


def build_app(
    db: AsyncDatabaseManager,
    dependency: Callable[..., Any],
    handler: Callable[[Any, AsyncSession], Any] | None = None,
    *,
    first: Callable[..., Any] | None = None,
) -> FastAPI:
    """Mount one route behind ``dependency``.

    Args:
        db (AsyncDatabaseManager): Where the request session comes from.
        dependency (Callable[..., Any]): The user dependency under test.
        handler (Callable[[Any, AsyncSession], Any] | None): What the route
            does with the user and the request session.
        first (Callable[..., Any] | None): A dependency resolved before the
            user's.

    Returns:
        FastAPI: The application.
    """
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/", dependencies=[] if first is None else [Depends(first)])
    async def root(
        current: Any = Depends(dependency),
        session: AsyncSession = Depends(db.session_dependency),
    ) -> dict[str, Any]:
        """Run ``handler``.

        Args:
            current (Any): The resolved user.
            session (AsyncSession): The request session.

        Returns:
            dict[str, Any]: What the handler reported.
        """
        return {"result": None if handler is None else await handler(current, session)}

    return app


async def call(app: FastAPI, access: str | None, times: int = 1) -> list[Response]:
    """Send ``times`` requests, one after the other.

    Args:
        app (FastAPI): The application.
        access (str | None): The bearer token, if any.
        times (int): How many requests.

    Returns:
        list[Response]: The responses.
    """
    headers = {} if access is None else {"Authorization": f"Bearer {access}"}
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://t",
    ) as client:
        return [await client.get("/", headers=headers) for _ in range(times)]


class TestOneUpdatePerInterval:
    """The precision asked for is the precision paid for."""

    async def test_requests_inside_the_interval(self, stack: Stack) -> None:
        before = utcnow()
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        responses = await call(app, stack.access, times=5)

        assert [r.status_code for r in responses] == [200] * 5
        assert len(stack.updates) == 1
        recorded = (await stack.stored()).last_active_at
        assert recorded is not None
        assert before <= recorded <= utcnow()

    async def test_concurrent_requests(self, stack: Stack) -> None:
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        await asyncio.gather(*(call(app, stack.access) for _ in range(8)))

        assert len(stack.updates) == 1

    async def test_the_next_interval_writes_again(
        self, stack: Stack, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )
        await call(app, stack.access)
        later = utcnow() + EVERY + timedelta(seconds=1)
        monkeypatch.setattr(_activity, "utcnow", lambda: later)

        await call(app, stack.access, times=3)

        assert len(stack.updates) == 2
        assert (await stack.stored()).last_active_at == later

    async def test_another_worker_does_not_write_over_a_fresh_value(
        self, stack: Stack
    ) -> None:
        """Each worker remembers on its own; the ``WHERE`` settles between them."""
        fresh = utcnow() - timedelta(minutes=1)
        await stack.edit(last_active_at=fresh)
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        await call(app, stack.access, times=3)

        assert (await stack.stored()).last_active_at == fresh
        assert len(stack.updates) == 1

    async def test_a_column_without_time_zone(self, stack: Stack) -> None:
        """The value reads back naive, and is still compared as UTC."""
        service = make_service(stack.db, _NaiveUser, _NaiveUserToken)
        async with stack.db.get_session_context() as session:
            user, _ = await service.signup(
                session, email="bia@example.com", password="strong-pass-12-chars"
            )
            access, _ = service.issue_jwt_pair(user)
        app = build_app(stack.db, service.current_user_dependency(track_activity=EVERY))

        responses = await call(app, access, times=2)

        assert [r.status_code for r in responses] == [200, 200], responses[0].text
        async with stack.db.get_session_context() as session:
            row = (await session.execute(select(_NaiveUser))).scalar_one()
        assert row.last_active_at is not None

    async def test_off_by_default(self, stack: Stack) -> None:
        app = build_app(stack.db, stack.service.current_user_dependency())

        await call(app, stack.access, times=2)

        assert stack.updates == []
        assert (await stack.stored()).last_active_at is None


class TestTheRequestIsLeftAlone:
    """The write has its own session, opened before the request's transaction."""

    async def test_the_loaded_user_is_whole_and_current(self, stack: Stack) -> None:
        async def handler(user: _ActivityUser, session: AsyncSession) -> list[Any]:
            """Report the state of the loaded user."""
            state = inspect(user)
            return [
                sorted(state.expired_attributes),
                user in session,
                user.last_active_at is not None,
            ]

        app = build_app(
            stack.db,
            stack.service.current_user_dependency(track_activity=EVERY),
            handler,
        )

        [response] = await call(app, stack.access)

        assert response.json() == {"result": [[], True, True]}

    async def test_work_the_request_did_not_commit_stays_uncommitted(
        self, stack: Stack
    ) -> None:
        async def handler(user: _ActivityUser, session: AsyncSession) -> None:
            """Flush a change and fail before committing it."""
            user.email = "changed@example.com"
            await session.flush()
            raise RuntimeError("boom")

        app = build_app(
            stack.db,
            stack.service.current_user_dependency(track_activity=EVERY),
            handler,
        )

        [response] = await call(app, stack.access)

        assert response.status_code == 500
        stored = await stack.stored()
        assert stored.email == "ana@example.com"
        assert stored.last_active_at is not None

    async def test_the_request_can_still_write(self, stack: Stack) -> None:
        """A second connection committing mid-request would lock this out."""

        async def handler(user: _ActivityUser, session: AsyncSession) -> None:
            """Change the user and commit."""
            user.email = "changed@example.com"
            await session.commit()

        app = build_app(
            stack.db,
            stack.service.current_user_dependency(track_activity=EVERY),
            handler,
        )

        [response] = await call(app, stack.access)

        assert response.status_code == 200, response.text
        assert (await stack.stored()).email == "changed@example.com"

    async def test_no_second_connection_is_held(self, stack: Stack) -> None:
        """With a pool of one, asking for a second would wait on itself."""
        engine = create_async_engine(
            stack.db.engine.url,
            poolclass=AsyncAdaptedQueuePool,
            pool_size=1,
            max_overflow=0,
            pool_timeout=0.5,
        )
        db = AsyncDatabaseManager.from_engine(engine)
        app = build_app(
            db, make_service(db).current_user_dependency(track_activity=EVERY)
        )

        [response] = await call(app, stack.access)
        await engine.dispose()

        assert response.status_code == 200, response.text
        assert (await stack.stored()).last_active_at is not None

    async def test_updated_at_does_not_move(self, stack: Stack) -> None:
        """Using the account is not editing it."""
        before = (await stack.stored()).updated_at
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        await call(app, stack.access)

        assert (await stack.stored()).updated_at == before


class TestFailureIsLogged:
    """Nobody loses a request to a statistic."""

    @pytest.mark.parametrize("failure", ["error", "hang"])
    async def test_the_request_goes_on(
        self,
        stack: Stack,
        failure: str,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        attempts: list[str] = []

        class Broken:
            """A session that cannot be opened."""

            async def __aenter__(self) -> AsyncSession:
                """Fail, or never answer."""
                attempts.append(failure)
                if failure == "hang":
                    await asyncio.sleep(60)
                raise ConnectionError("database went away")

            async def __aexit__(self, *exc: object) -> None:
                """Nothing was opened."""

        def broken() -> AbstractAsyncContextManager[AsyncSession]:
            """Stand in for ``get_session_context``.

            Returns:
                AbstractAsyncContextManager[AsyncSession]: The broken one.
            """
            return Broken()

        monkeypatch.setattr(_activity, "WRITE_TIMEOUT_SECONDS", 0.05)
        monkeypatch.setattr(stack.db, "get_session_context", broken)
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        responses = await call(app, stack.access, times=3)

        assert [r.status_code for r in responses] == [200] * 3
        records = [r for r in caplog.records if r.name == ACTIVITY_LOGGER]
        assert [r.levelno for r in records] == [logging.WARNING]
        assert str(stack.user.id) in records[0].getMessage()
        assert len(attempts) == 1

    async def test_it_is_tried_again_before_the_interval_ends(
        self, stack: Stack, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )
        with monkeypatch.context() as broken:
            broken.setattr(_activity, "WRITE_TIMEOUT_SECONDS", 0)
            await call(app, stack.access)
        assert (await stack.stored()).last_active_at is None
        later = utcnow() + timedelta(seconds=_activity.RETRY_SECONDS + 1)
        monkeypatch.setattr(_activity, "utcnow", lambda: later)

        await call(app, stack.access)

        assert (await stack.stored()).last_active_at == later

    async def test_sqlite_with_the_request_transaction_already_open(
        self, stack: Stack, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Writing would lock the request's own write out, so it is skipped."""

        async def reads_first(
            session: AsyncSession = Depends(stack.db.session_dependency),
        ) -> None:
            """Use the request session before the user is resolved."""
            await session.execute(select(_ActivityUser.id))

        async def handler(user: _ActivityUser, session: AsyncSession) -> None:
            """Change the user and commit."""
            user.email = "changed@example.com"
            await session.commit()

        app = build_app(
            stack.db,
            stack.service.current_user_dependency(track_activity=EVERY),
            handler,
            first=reads_first,
        )

        [response] = await call(app, stack.access)

        assert response.status_code == 200, response.text
        assert (await stack.stored()).last_active_at is None
        assert "SQLite" in caplog.text


class TestWhoCounts:
    """Only the person, on an account the route serves."""

    async def test_an_impersonated_session_does_not(self, stack: Stack) -> None:
        operated = stack.service.jwt.encode(
            {"sub": str(stack.user.id), "typ": "access", "act": {"sub": "op7"}}
        )
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        [response] = await call(app, operated)

        assert response.status_code == 200
        assert (await stack.stored()).last_active_at is None

    @pytest.mark.parametrize("column", ["is_active", "deleted_at"])
    async def test_a_refused_account_does_not(self, stack: Stack, column: str) -> None:
        await stack.edit(**{column: utcnow() if column == "deleted_at" else False})
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        [response] = await call(app, stack.access)

        assert response.status_code == 403
        assert (await stack.stored()).last_active_at is None

    async def test_an_inactive_account_the_route_serves_does(
        self, stack: Stack
    ) -> None:
        await stack.edit(is_active=False)
        app = build_app(
            stack.db,
            stack.service.current_user_dependency(
                track_activity=EVERY, require_active=False
            ),
        )

        [response] = await call(app, stack.access)

        assert response.status_code == 200
        assert (await stack.stored()).last_active_at is not None

    async def test_a_visitor_does_not(self, stack: Stack) -> None:
        app = build_app(
            stack.db,
            stack.service.current_user_dependency(track_activity=EVERY, optional=True),
        )

        [response] = await call(app, None)

        assert response.status_code == 200
        assert stack.updates == []

    async def test_a_subject_that_is_no_id_is_just_refused(self, stack: Stack) -> None:
        app = build_app(
            stack.db, stack.service.current_user_dependency(track_activity=EVERY)
        )

        [response] = await call(
            app, stack.service.jwt.encode({"sub": "not-a-uuid", "typ": "access"})
        )

        assert response.status_code == 401
        assert stack.updates == []


class TestRefusedAtConstruction:
    """A tracking that could never write does not get mounted."""

    @pytest.mark.parametrize("interval", [timedelta(0), timedelta(minutes=-5)])
    async def test_interval_that_is_not_positive(
        self, stack: Stack, interval: timedelta
    ) -> None:
        with pytest.raises(ValueError, match="track_activity"):
            stack.service.current_user_dependency(track_activity=interval)

    async def test_model_without_the_column(self, stack: Stack) -> None:
        service = make_service(stack.db, _PlainUser, _PlainUserToken)
        with pytest.raises(RuntimeError, match="LastActiveMixin"):
            service.current_user_dependency(track_activity=EVERY)


class TestSignup:
    """A sign-up form does not decide when the account was used."""

    async def test_the_column_is_protected_only_with_the_mixin(
        self, stack: Stack
    ) -> None:
        plain = make_service(stack.db, _PlainUser, _PlainUserToken)
        assert "last_active_at" in stack.service.signup_protected_fields()
        assert "last_active_at" not in plain.signup_protected_fields()


class TestMemoryIsBounded:
    """The process remembers a bounded number of accounts."""

    async def test_the_oldest_leave_first(
        self, stack: Stack, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(_activity, "MAX_REMEMBERED", 1)
        tracker = _activity.ActivityTracker(
            stack.db, _ActivityUser, EVERY, require_live=True
        )
        other = make_service(stack.db)
        async with stack.db.get_session_context() as session:
            second, _ = await other.signup(
                session, email="bia@example.com", password="strong-pass-12-chars"
            )
        for account in (stack.user, second, stack.user):
            await tracker.record({"sub": str(account.id)}, None)

        assert len(tracker) == 1
        assert len(stack.updates) == 3
