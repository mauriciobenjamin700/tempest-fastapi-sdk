"""What a dead-letter row keeps for a service with personal data (#1054).

The message is redacted, the traceback is stored as frames, and the call's
arguments are kept, cut down or left out — in which case the requeue
action refuses to rerun the row.
"""

from __future__ import annotations

import html
from collections.abc import AsyncGenerator
from typing import Any

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from taskiq import InMemoryBroker

from tempest_fastapi_sdk.admin import (
    AdminActionContext,
    AdminSite,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import AsyncDatabaseManager, BaseRepository, BaseUserModel
from tempest_fastapi_sdk.tasks import (
    BaseDeadLetterModel,
    DbDeadLetterSink,
    DeadLetter,
    TaskQueue,
    make_dead_letter_admin_model,
    make_dead_letter_model,
    make_requeue_action,
)
from tempest_fastapi_sdk.testing import admin_login

_DeadLetterModel = make_dead_letter_model(
    tablename="dl_privacy_test", class_name="DlPrivacyTestModel"
)

SECRET_MESSAGE: str = "falhou para ana@example.com token=abc"


class _DeadLetterRepository(BaseRepository[Any]):
    """Repository the requeue action reads the rows through."""

    def __init__(self, session: Any) -> None:
        """Bind to the test table.

        Args:
            session (Any): The session.
        """
        super().__init__(session, model=_DeadLetterModel)

    def map_to_schema(self, instance: Any) -> Any:
        """Return the row.

        Args:
            instance (Any): The row.

        Returns:
            Any: The row.
        """
        return instance

    def map_to_model(self, data: dict[str, Any]) -> Any:
        """Build a row.

        Args:
            data (dict[str, Any]): Columns.

        Returns:
            Any: The row.
        """
        return _DeadLetterModel(**data)

    def map_to_response(self, instance: Any) -> Any:
        """Return the row.

        Args:
            instance (Any): The row.

        Returns:
            Any: The row.
        """
        return instance


@pytest_asyncio.fixture
async def db() -> AsyncGenerator[AsyncDatabaseManager]:
    """Yield an in-memory database with the dead-letter table.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    manager = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await manager.connect()
    await manager.create_tables()
    try:
        yield manager
    finally:
        await manager.drop_tables()
        await manager.disconnect()


async def _rows(db: AsyncDatabaseManager) -> list[BaseDeadLetterModel]:
    """Read every stored dead letter.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        list[BaseDeadLetterModel]: The rows.
    """
    async with db.get_session_context() as session:
        return list((await session.execute(select(_DeadLetterModel))).scalars())


async def _run_failing_task(db: AsyncDatabaseManager, sink: DbDeadLetterSink) -> None:
    """Run a real task that raises with personal data, through ``sink``.

    Args:
        db (AsyncDatabaseManager): Unused; keeps the fixture alive.
        sink (DbDeadLetterSink): The sink under test.
    """
    tq = TaskQueue(InMemoryBroker())
    tq.dead_letter(sink)

    @tq.task(name="jobs:grade")
    async def grade(email: str, *, content: str) -> None:
        """Fail with the student's e-mail in the message.

        Args:
            email (str): Goes into the message.
            content (str): The student's text.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(f"falhou para {email} token=abc")

    await tq.connect()
    await (await grade.enqueue("ana@example.com", content="texto")).wait_result()
    await tq.disconnect()


class TestRedactedError:
    """The stored message goes through the same steps as the 500 log."""

    async def test_message_is_redacted_and_traceback_stored(
        self, db: AsyncDatabaseManager
    ) -> None:
        """No e-mail, no token; the frames name the failing function."""
        await _run_failing_task(db, DbDeadLetterSink(db, _DeadLetterModel))
        [row] = await _rows(db)
        assert "ana@example.com" not in row.error
        assert "abc" not in row.error
        assert row.error_type == "RuntimeError"
        assert row.traceback is not None
        assert row.traceback.splitlines()[-1].endswith(" in grade")
        assert "raise RuntimeError" not in row.traceback

    async def test_policy_none_keeps_the_raw_message(
        self, db: AsyncDatabaseManager
    ) -> None:
        """``policy=None`` and ``redact_exception=None`` store it as raised."""
        sink = DbDeadLetterSink(
            db, _DeadLetterModel, policy=None, redact_exception=None
        )
        await _run_failing_task(db, sink)
        [row] = await _rows(db)
        assert row.error == SECRET_MESSAGE

    async def test_a_database_error_detail_is_replaced(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The Postgres ``DETAIL`` with the row's values never reaches the row."""
        exc = IntegrityError(
            "INSERT INTO users ...",
            {"email": "ana@example.com"},
            Exception(
                "duplicate key value violates unique constraint\n"
                "DETAIL:  Key (cpf)=(123.456.789-00) already exists."
            ),
        )
        await DbDeadLetterSink(db, _DeadLetterModel)(
            DeadLetter(task_name="jobs:x", task_id="1", exception=exc, retries=1)
        )
        [row] = await _rows(db)
        assert "123.456.789-00" not in row.error
        assert "ana@example.com" not in row.error


class TestStoredArguments:
    """``store_arguments`` decides what of the call is kept."""

    async def test_default_keeps_the_whole_call(self, db: AsyncDatabaseManager) -> None:
        """Unchanged default: the call is kept and can be requeued."""
        await _run_failing_task(db, DbDeadLetterSink(db, _DeadLetterModel))
        [row] = await _rows(db)
        assert row.args == ["ana@example.com"]
        assert row.kwargs == {"content": "texto"}
        assert row.requeueable is True

    async def test_false_keeps_nothing(self, db: AsyncDatabaseManager) -> None:
        """``store_arguments=False``: ``[]`` and ``{}``, not requeueable."""
        sink = DbDeadLetterSink(db, _DeadLetterModel, store_arguments=False)
        await _run_failing_task(db, sink)
        [row] = await _rows(db)
        assert row.args == []
        assert row.kwargs == {}
        assert row.requeueable is False

    async def test_a_callable_picks_what_stays(self, db: AsyncDatabaseManager) -> None:
        """The service keeps what it chooses — here, no argument but a flag."""

        def only_flag(dead_letter: DeadLetter) -> tuple[list[Any], dict[str, Any]]:
            """Keep whether the call had content, not the content.

            Args:
                dead_letter (DeadLetter): The failed call.

            Returns:
                tuple[list[Any], dict[str, Any]]: What to store.
            """
            return [], {"had_content": "content" in dead_letter.kwargs}

        sink = DbDeadLetterSink(db, _DeadLetterModel, store_arguments=only_flag)
        await _run_failing_task(db, sink)
        [row] = await _rows(db)
        assert row.args == []
        assert row.kwargs == {"had_content": True}
        assert row.requeueable is False


class TestRequeueSkipsPartialRows:
    """Rerunning a task with arguments it was not called with is a new call."""

    async def test_partial_row_is_not_requeued(self, db: AsyncDatabaseManager) -> None:
        """The action skips it, says why, and keeps the row."""
        tq = TaskQueue(InMemoryBroker())
        calls: list[tuple[Any, ...]] = []

        @tq.task(name="jobs:grade")
        async def grade(*args: Any) -> None:
            """Record the call.

            Args:
                *args (Any): The call's arguments.
            """
            calls.append(args)

        await DbDeadLetterSink(db, _DeadLetterModel, store_arguments=False)(
            DeadLetter(
                task_name="jobs:grade",
                task_id="1",
                exception=ValueError("x"),
                retries=1,
                args=["ana@example.com"],
            )
        )
        [row] = await _rows(db)
        await tq.connect()
        async with db.get_session_context() as session:
            ctx = AdminActionContext(
                ids=[row.id],
                repository=_DeadLetterRepository(session),
                db_session=session,
                request=None,
                session=None,
                principal=None,
            )
            result = await make_requeue_action(tq)(ctx)
        await tq.disconnect()

        assert calls == []
        assert result is not None
        assert "Skipped 1 (arguments not stored)" in result.message
        assert len(await _rows(db)) == 1


class _PanelUser(BaseUserModel):
    """Admin user table for the panel test."""

    __tablename__ = "dl_privacy_panel_users"


class TestPanelDetail:
    """The receipt's claim: the traceback shows on the panel's detail view."""

    async def test_detail_view_shows_the_traceback(
        self, db: AsyncDatabaseManager
    ) -> None:
        """The stored frames render on ``/admin/m/<table>/<id>``."""
        async with db.get_session_context() as session:
            user = _PanelUser(
                email="root@example.com", hashed_password="", is_admin=True
            )
            user.set_password("hunter2")
            session.add(user)
        await _run_failing_task(db, DbDeadLetterSink(db, _DeadLetterModel))
        [row] = await _rows(db)
        assert row.traceback is not None
        site = AdminSite(title="Ops")
        site.register(make_dead_letter_admin_model(_DeadLetterModel))
        app = FastAPI()
        app.include_router(
            make_admin_router(
                site,
                db=db,
                auth_backend=UserModelAuthBackend(_PanelUser),
                secret_key="x" * 48,
                cookie_secure=False,
                show_metrics=False,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            await admin_login(client, "root@example.com", "hunter2")
            page = await client.get(
                f"/admin/m/{_DeadLetterModel.__tablename__}/{row.id}"
            )
        assert page.status_code == 200
        last_frame = row.traceback.splitlines()[-1]
        assert html.escape(last_frame, quote=False) in page.text
