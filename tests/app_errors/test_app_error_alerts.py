"""Tests for app error severity and the alert it drives."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.alerts import (
    AlertNotifier,
    EmailAlertChannel,
    static_recipients,
)
from tempest_fastapi_sdk.app_errors import (
    AppErrorFilterSchema,
    AppErrorReportSchema,
    AppErrorService,
    AppErrorSeverityEnum,
    AppPlatformEnum,
    make_app_error_model,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.testing.fakes import FakeEmailUtils
from tests._seed import seed_users


class _SeverityUser(BaseUserModel):
    __tablename__ = "severity_users"


_SeverityError = make_app_error_model(
    user_table="severity_users",
    tablename="severity_app_errors",
    class_name="_SeverityAppError",
)


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    """Yield a session over a fresh in-memory database.

    Returns:
        AsyncIterator[AsyncSession]: The session.
    """
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


def _service(
    session: AsyncSession,
    mailer: FakeEmailUtils,
    *,
    minimum: AppErrorSeverityEnum = AppErrorSeverityEnum.FATAL,
) -> AppErrorService:
    """Build the service with an e-mail notifier.

    Args:
        session (AsyncSession): The test session.
        mailer (FakeEmailUtils): Collects the alerts.
        minimum (AppErrorSeverityEnum): Lowest severity that alerts.

    Returns:
        AppErrorService: The service.
    """
    notifier = AlertNotifier(
        EmailAlertChannel(mailer), static_recipients(["ops@example.test"])
    )
    return AppErrorService(
        BaseRepository(session, model=_SeverityError),
        notifier=notifier,
        alert_min_severity=minimum,
    )


def _report(**overrides: object) -> AppErrorReportSchema:
    """Build a report.

    Args:
        **overrides (object): Fields to override.

    Returns:
        AppErrorReportSchema: The report.
    """
    fields: dict[str, object] = {
        "code": "CHECKOUT_CRASH",
        "message": "NullPointerException at Cart.total for ana@example.com",
        "platform": AppPlatformEnum.ANDROID,
        "app_version": "2.1.0",
        "device_id": "device-abc-123",
    }
    fields.update(overrides)
    return AppErrorReportSchema(**fields)


class TestSeverity:
    """The field and its order."""

    def test_default_is_error(self) -> None:
        """An app that predates the field keeps working."""
        assert _report().severity == AppErrorSeverityEnum.ERROR

    @pytest.mark.parametrize(
        ("value", "minimum", "expected"),
        [
            (AppErrorSeverityEnum.FATAL, AppErrorSeverityEnum.FATAL, True),
            (AppErrorSeverityEnum.FATAL, AppErrorSeverityEnum.ERROR, True),
            (AppErrorSeverityEnum.ERROR, AppErrorSeverityEnum.FATAL, False),
            (AppErrorSeverityEnum.INFO, AppErrorSeverityEnum.WARNING, False),
        ],
    )
    def test_at_least_follows_declaration_order(
        self,
        value: AppErrorSeverityEnum,
        minimum: AppErrorSeverityEnum,
        expected: bool,
    ) -> None:
        """``FATAL`` is at least ``ERROR``; ``INFO`` is below ``WARNING``."""
        assert value.at_least(minimum) is expected

    async def test_severity_is_stored_and_filterable(
        self, db_session: AsyncSession
    ) -> None:
        """The column persists and the listing can isolate crashes."""
        service = _service(db_session, FakeEmailUtils())
        await service.report_error(_report(severity=AppErrorSeverityEnum.FATAL))
        await service.report_error(_report(severity=AppErrorSeverityEnum.INFO))

        page = await service.list_errors(
            AppErrorFilterSchema(severity=AppErrorSeverityEnum.FATAL)
        )

        assert page.total == 1
        assert page.items[0].severity == AppErrorSeverityEnum.FATAL

    async def test_server_default_fills_rows_written_without_it(
        self, db_session: AsyncSession
    ) -> None:
        """A row inserted without the column reads back as ``error``."""
        await db_session.execute(
            text(
                "INSERT INTO severity_app_errors "
                "(id, code, message, platform, is_active, created_at, updated_at) "
                "VALUES ('00000000000000000000000000000001', 'OLD', 'm', 'ios', 1, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )
        severity = (
            await db_session.execute(text("SELECT severity FROM severity_app_errors"))
        ).scalar_one()

        assert severity == "error"


class TestAlert:
    """Reports at or above the threshold e-mail the admins."""

    async def test_fatal_report_alerts(self, db_session: AsyncSession) -> None:
        """The default threshold is ``FATAL``."""
        mailer = FakeEmailUtils()
        service = _service(db_session, mailer)

        stored = await service.report_error(
            _report(severity=AppErrorSeverityEnum.FATAL)
        )
        assert service.notifier is not None
        await service.notifier.drain()

        assert len(mailer.outbox) == 1
        sent = mailer.outbox[0]
        assert sent.subject == "[ALERT] App fatal on android 2.1.0: CHECKOUT_CRASH"
        assert f"report_id: {stored.id}" in sent.body

    async def test_error_report_does_not_alert_by_default(
        self, db_session: AsyncSession
    ) -> None:
        """``ERROR`` is below the default threshold."""
        mailer = FakeEmailUtils()
        service = _service(db_session, mailer)

        await service.report_error(_report())
        assert service.notifier is not None
        await service.notifier.drain()

        assert mailer.outbox == []

    async def test_lower_threshold_alerts_on_error(
        self, db_session: AsyncSession
    ) -> None:
        """``ALERT_APP_MIN_SEVERITY=error`` widens it."""
        mailer = FakeEmailUtils()
        service = _service(db_session, mailer, minimum=AppErrorSeverityEnum.ERROR)

        await service.report_error(_report())
        assert service.notifier is not None
        await service.notifier.drain()

        assert len(mailer.outbox) == 1

    async def test_alert_leaves_out_user_device_and_email(
        self, db_session: AsyncSession
    ) -> None:
        """``user_id``, ``device_id`` and the e-mail in the message stay out."""
        mailer = FakeEmailUtils()
        service = _service(db_session, mailer)
        [user_id] = await seed_users(db_session, _SeverityUser, 1)

        await service.report_error(
            _report(severity=AppErrorSeverityEnum.FATAL), user_id=user_id
        )
        assert service.notifier is not None
        await service.notifier.drain()

        body = mailer.outbox[0].body
        assert str(user_id) not in body
        assert "device-abc-123" not in body
        assert "ana@example.com" not in body

    async def test_repeated_crash_is_one_email(self, db_session: AsyncSession) -> None:
        """Same code, platform and build inside the window: one e-mail."""
        mailer = FakeEmailUtils()
        service = _service(db_session, mailer)

        for _ in range(5):
            await service.report_error(_report(severity=AppErrorSeverityEnum.FATAL))
        assert service.notifier is not None
        await service.notifier.drain()

        assert len(mailer.outbox) == 1
