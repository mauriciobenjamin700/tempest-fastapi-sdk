"""The secrets a service generates on its first boot and keeps in the database."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from collections.abc import AsyncGenerator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.schema import CreateTable

from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager,
    BaseServiceSecretModel,
    SecretText,
    ServiceSecretError,
    audit_redacted_columns,
    make_service_secret_model,
    resolve_service_secret,
)
from tempest_fastapi_sdk.db import service_secret as module
from tempest_fastapi_sdk.db.enum_migrations import render_enum_types
from tests._postgres import postgres_server

PLACEHOLDER: str = "change-me-change-me-change-me-32"
CONFIGURED: str = "configured-key-with-more-than-32-characters"
TABLE: str = "service_secrets_under_test"
STORED: str = "stored-key-with-more-than-thirty-two-characters"

ServiceSecretModel: type[BaseServiceSecretModel] = make_service_secret_model(
    tablename=TABLE
)

BOOT_SCRIPT: str = """
import asyncio, sys
from tempest_fastapi_sdk.db import (
    AsyncDatabaseManager, make_service_secret_model, resolve_service_secret,
)

Model = make_service_secret_model(tablename="service_secrets_under_test")


async def main() -> None:
    db = AsyncDatabaseManager(sys.argv[1])
    async with db.lifespan():
        print("ready", flush=True)
        await asyncio.to_thread(sys.stdin.readline)
        key = await resolve_service_secret(db, Model, name="jwt")
        print(key.get_secret_value(), flush=True)


asyncio.run(main())
"""
"""One replica booting: connects, waits for the signal, resolves the key."""


async def create_table(url: str) -> AsyncDatabaseManager:
    """Connect to ``url`` and create the secrets table there.

    Args:
        url (str): The database URL.

    Returns:
        AsyncDatabaseManager: The connected manager.
    """
    manager = AsyncDatabaseManager(url)
    await manager.connect()
    async with manager.get_session_context() as session:
        await session.execute(CreateTable(ServiceSecretModel.metadata.tables[TABLE]))
    return manager


def boot_replicas(url: str, count: int) -> list[str]:
    """Boot ``count`` processes and release them at the same time.

    Args:
        url (str): The database URL.
        count (int): How many replicas.

    Returns:
        list[str]: The key each one resolved.
    """
    replicas = [
        subprocess.Popen(
            [sys.executable, "-c", BOOT_SCRIPT, url],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(count)
    ]
    for replica in replicas:
        assert replica.stdout is not None
        assert replica.stdout.readline() == "ready\n"
    for replica in replicas:
        assert replica.stdin is not None
        replica.stdin.write("go\n")
        replica.stdin.flush()
    return [replica.communicate(timeout=60)[0].strip() for replica in replicas]


@pytest.fixture
def url(tmp_path: Path) -> str:
    """Return the URL of a SQLite file of this test.

    Args:
        tmp_path (Path): The test's directory.

    Returns:
        str: The URL.
    """
    return f"sqlite+aiosqlite:///{tmp_path / 'service.db'}"


@pytest_asyncio.fixture
async def manager(url: str) -> AsyncGenerator[AsyncDatabaseManager]:
    """Yield a manager whose database has the secrets table.

    Args:
        url (str): The database URL.

    Yields:
        AsyncDatabaseManager: The connected manager.
    """
    db = await create_table(url)
    try:
        yield db
    finally:
        await db.disconnect()


async def _store(db: AsyncDatabaseManager, value: str, *, active: bool = True) -> None:
    """Write a row without the model's validation, as a person would by hand.

    Args:
        db (AsyncDatabaseManager): The database.
        value (str): The stored value.
        active (bool): The ``is_active`` flag.
    """
    async with db.get_session_context() as session:
        await session.execute(
            sa.insert(ServiceSecretModel).values(
                name="jwt", value=value, is_active=active
            )
        )


async def _stored(db: AsyncDatabaseManager) -> list[str]:
    """Return the plain text of every row.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        list[str]: The stored values.
    """
    async with db.get_session_context() as session:
        rows = await session.execute(
            text("SELECT value FROM service_secrets_under_test")
        )
        return [str(row[0]) for row in rows]


class TestOrder:
    """Configured, then stored, then generated."""

    async def test_first_boot_generates_and_stores(
        self, manager: AsyncDatabaseManager
    ) -> None:
        key = await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert len(key.get_secret_value()) >= 64
        assert await _stored(manager) == [key.get_secret_value()]

    async def test_second_boot_reads_the_same_key(
        self, manager: AsyncDatabaseManager
    ) -> None:
        first = await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        second = await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert first == second

    async def test_two_names_are_two_keys(self, manager: AsyncDatabaseManager) -> None:
        jwt = await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        other = await resolve_service_secret(manager, ServiceSecretModel, name="logs")
        assert jwt != other

    async def test_configured_wins_over_the_row(
        self, manager: AsyncDatabaseManager
    ) -> None:
        await _store(manager, STORED)
        key = await resolve_service_secret(
            manager, ServiceSecretModel, name="jwt", configured=SecretStr(CONFIGURED)
        )
        assert key.get_secret_value() == CONFIGURED

    async def test_configured_is_not_written(
        self, manager: AsyncDatabaseManager
    ) -> None:
        await resolve_service_secret(
            manager, ServiceSecretModel, name="jwt", configured=CONFIGURED
        )
        assert await _stored(manager) == []

    @pytest.mark.parametrize(
        "configured", [None, "", "   ", PLACEHOLDER, "CHANGE-ME-" * 5]
    )
    async def test_placeholder_counts_as_not_configured(
        self, manager: AsyncDatabaseManager, configured: str | None
    ) -> None:
        await _store(manager, STORED)
        key = await resolve_service_secret(
            manager, ServiceSecretModel, name="jwt", configured=configured
        )
        assert key.get_secret_value() == STORED


class TestRefusals:
    """Whatever cannot sign safely stops the boot, without showing the value."""

    async def test_short_configured_value(self, manager: AsyncDatabaseManager) -> None:
        with pytest.raises(ValueError, match="shorter than 32") as caught:
            await resolve_service_secret(
                manager, ServiceSecretModel, name="jwt", configured="hunter2-hunter2"
            )
        assert "hunter2" not in str(caught.value)
        assert await _stored(manager) == []

    @pytest.mark.parametrize("value", [PLACEHOLDER, "hunter2-hunter2", " " * 40])
    async def test_weak_row(self, manager: AsyncDatabaseManager, value: str) -> None:
        await _store(manager, value)
        with pytest.raises(ServiceSecretError) as caught:
            await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert value not in str(caught.value)

    async def test_inactive_row(self, manager: AsyncDatabaseManager) -> None:
        await _store(manager, STORED, active=False)
        with pytest.raises(ServiceSecretError, match="inactive") as caught:
            await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert STORED not in str(caught.value)

    @pytest.mark.parametrize("name", ["", "  ", "x" * 101])
    async def test_name(self, manager: AsyncDatabaseManager, name: str) -> None:
        with pytest.raises(ValueError, match="name must have"):
            await resolve_service_secret(manager, ServiceSecretModel, name=name)

    async def test_failed_insert_does_not_return_an_unsaved_key(
        self,
        manager: AsyncDatabaseManager,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr("secrets.token_urlsafe", lambda _n: STORED)
        async with manager.get_session_context() as session:
            await session.execute(
                text(
                    "CREATE TRIGGER refuse BEFORE INSERT ON service_secrets_under_test "
                    "BEGIN SELECT RAISE(ABORT, 'read-only table'); END"
                )
            )
        with (
            caplog.at_level(logging.INFO),
            pytest.raises(ServiceSecretError, match="could not be stored") as caught,
        ):
            await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert caught.value.__cause__ is None
        assert caught.value.__context__ is None
        assert STORED not in str(caught.value)
        assert STORED not in caplog.text

    @pytest.mark.parametrize("value", [PLACEHOLDER, "hunter2-hunter2"])
    def test_model_refuses_a_weak_value(self, value: str) -> None:
        with pytest.raises(ValueError, match=r"ServiceSecretModel\.value") as caught:
            ServiceSecretModel(name="jwt", value=value)
        assert value not in str(caught.value)


class TestTheValueStaysOut:
    """Logs, ``repr`` and database errors read as a mask."""

    async def test_logs_of_a_first_and_a_second_boot(
        self, url: str, manager: AsyncDatabaseManager, caplog: pytest.LogCaptureFixture
    ) -> None:
        noisy = AsyncDatabaseManager(url, echo=True)
        with caplog.at_level(logging.INFO):
            key = await resolve_service_secret(noisy, ServiceSecretModel, name="jwt")
            await resolve_service_secret(noisy, ServiceSecretModel, name="jwt")
        await noisy.disconnect()
        assert "INSERT INTO service_secrets_under_test" in caplog.text
        assert "'jwt' generated and stored" in caplog.text
        assert key.get_secret_value() not in caplog.text

    async def test_row_repr_and_dict(self, manager: AsyncDatabaseManager) -> None:
        fresh = ServiceSecretModel(name="jwt", value=STORED)
        assert STORED not in repr(fresh)
        assert STORED not in str(fresh.to_dict())
        await _store(manager, STORED)
        async with manager.get_session_context() as session:
            row = (await session.execute(select(ServiceSecretModel))).scalar_one()
            assert row.value.get_secret_value() == STORED
            assert STORED not in repr(row)

    async def test_statement_error_hides_the_parameter(
        self, manager: AsyncDatabaseManager
    ) -> None:
        await _store(manager, STORED)
        with pytest.raises(StatementError) as caught:
            await _store(manager, CONFIGURED)
        assert "[parameters:" in str(caught.value)
        assert CONFIGURED not in str(caught.value)

    def test_audit_redacts_the_column(self) -> None:
        assert "value" in audit_redacted_columns(ServiceSecretModel)

    def test_migration_does_not_reference_the_sdk_type(self) -> None:
        rendered = render_enum_types("type", SecretText(), None)  # type: ignore[arg-type]
        assert rendered == "sa.Text()"


class TestRace:
    """Replicas that boot together end with one key."""

    async def test_loser_returns_the_winners_key(
        self, url: str, manager: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        both_saw_no_row = asyncio.Barrier(2)
        read = module._read
        reads: list[str | None] = []

        async def read_together(
            db: AsyncDatabaseManager, model: type[BaseServiceSecretModel], name: str
        ) -> SecretStr | None:
            found = await read(db, model, name)
            reads.append(None if found is None else found.get_secret_value())
            if len(reads) <= 2:
                await both_saw_no_row.wait()
            return found

        monkeypatch.setattr(module, "_read", read_together)
        other = AsyncDatabaseManager(url)
        first, second = await asyncio.gather(
            resolve_service_secret(manager, ServiceSecretModel, name="jwt"),
            resolve_service_secret(other, ServiceSecretModel, name="jwt"),
        )
        await other.disconnect()
        assert reads[:2] == [None, None]
        assert first == second
        assert await _stored(manager) == [first.get_secret_value()]

    async def test_separate_processes(
        self, url: str, manager: AsyncDatabaseManager
    ) -> None:
        keys = await asyncio.to_thread(boot_replicas, url, 4)
        assert keys == await _stored(manager) * 4


@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    """Yield the URL of a real PostgreSQL.

    Yields:
        str: ``TEST_POSTGRES_URL``, or the one of a container of this module.
    """
    with postgres_server("sdk-service-secret-pg", 55471) as server:
        yield server


@pytest.mark.docker
class TestPostgresLive(TestOrder, TestTheValueStaysOut, TestRace):
    """The same contract where two inserts wait on the unique index."""

    @pytest_asyncio.fixture
    async def url(self, postgres_url: str) -> str:
        """Return the server's URL after dropping the table.

        Args:
            postgres_url (str): URL from the container fixture.

        Returns:
            str: The URL.
        """
        db = AsyncDatabaseManager(postgres_url)
        async with db.lifespan(), db.get_session_context() as session:
            await session.execute(
                text("DROP TABLE IF EXISTS service_secrets_under_test")
            )
        return postgres_url

    async def test_rejected_row_quoted_by_the_server(
        self, manager: AsyncDatabaseManager, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr("secrets.token_urlsafe", lambda _n: STORED)
        async with manager.get_session_context() as session:
            await session.execute(
                text(
                    "ALTER TABLE service_secrets_under_test "
                    "ADD COLUMN owner text NOT NULL"
                )
            )
        with pytest.raises(IntegrityError) as raw:
            await _store(manager, STORED)
        assert STORED in str(raw.value)
        with pytest.raises(ServiceSecretError, match="IntegrityError") as caught:
            await resolve_service_secret(manager, ServiceSecretModel, name="jwt")
        assert caught.value.__context__ is None
        assert STORED not in str(caught.value)
