"""A delete refused by a ``RESTRICT`` foreign key is an answer, not a 500 (#1333)."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import ForeignKey, String, Uuid, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
)
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Inline,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.admin._delete_refusal import (
    _DeleteRefusedError,
    refusing_referenced,
)
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.exceptions import ConflictException
from tempest_fastapi_sdk.testing import admin_login


class RefUser(BaseUserModel):
    __tablename__ = "admin_ref_users"


class RefOwner(BaseModel):
    __tablename__ = "admin_ref_owner"
    name: Mapped[str] = mapped_column(String(32), nullable=False)


class RefAccount(BaseModel):
    __tablename__ = "admin_ref_account"
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(), ForeignKey("admin_ref_owner.id"), nullable=True
    )


class RefEntry(BaseModel):
    __tablename__ = "admin_ref_entry"
    account_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("admin_ref_account.id", ondelete="RESTRICT"),
        nullable=False,
    )


class KeepingRepository(BaseRepository[RefAccount]):
    """Refuses a delete in the domain's own words."""

    def __init__(self, session: AsyncSession) -> None:
        """Bind to the accounts.

        Args:
            session (AsyncSession): The session.
        """
        super().__init__(session, model=RefAccount)

    async def delete(self, id: UUID) -> None:
        """Refuse.

        Args:
            id (UUID): The row.

        Raises:
            ConflictException: Always.
        """
        raise ConflictException(message="Close the account first.")


_SLUG = RefAccount.__tablename__
_OWNER = RefOwner.__tablename__
_REFERENCED = "still referenced by other records"

Panel = tuple[AsyncClient, AsyncDatabaseManager, dict[str, str]]
Build = Callable[..., Any]


@pytest.fixture
async def db() -> AsyncIterator[AsyncDatabaseManager]:
    manager = AsyncDatabaseManager(
        "sqlite+aiosqlite:///:memory:", sqlite_foreign_keys=True
    )
    await manager.connect()
    await manager.create_tables()
    yield manager
    await manager.drop_tables()
    await manager.disconnect()


async def _panel(db: AsyncDatabaseManager, **options: Any) -> Panel:
    """Serve a panel with one referenced account and one free.

    Args:
        db (AsyncDatabaseManager): The database.
        **options (Any): ``AdminModel`` options of the account.

    Returns:
        Panel: A signed-in client, the database and the ids by name.
    """
    async with db.get_session_context() as session:
        user = RefUser(email="root@example.com", hashed_password="", is_admin=True)
        user.set_password("hunter2")
        owner = RefOwner(name="owner")
        session.add_all([user, owner])
        await session.flush()
        used = RefAccount(name="used", owner_id=owner.id)
        free = RefAccount(name="free", owner_id=owner.id)
        session.add_all([used, free])
        await session.flush()
        session.add(RefEntry(account_id=used.id))
        await session.commit()
        ids = {"used": str(used.id), "free": str(free.id), "owner": str(owner.id)}
    site = AdminSite(title="Refs")
    site.register(AdminModel(model=RefAccount, **options))
    site.register(
        AdminModel(
            model=RefOwner,
            inlines=[
                Inline(
                    RefAccount,
                    RefAccount.owner_id,
                    list_display=[RefAccount.name],
                    editable=True,
                    can_delete=True,
                )
            ],
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(RefUser),
            secret_key="r" * 48,
            cookie_secure=False,
        )
    )
    client = AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        follow_redirects=True,
    )
    await admin_login(client, "root@example.com", "hunter2")
    return client, db, ids


async def _post(client: AsyncClient, page: str, path: str, **extra: Any) -> Response:
    """Post a form of ``page``.

    Args:
        client (AsyncClient): The signed-in client.
        page (str): Where the CSRF token is.
        path (str): Where to post.
        **extra (Any): ``data`` fields, and ``headers``.

    Returns:
        Response: The answer, redirects followed.
    """
    headers = extra.pop("headers", None)
    html = (await client.get(page)).text
    found = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert found is not None
    data = {"csrf_token": found.group(1), **extra}
    return await client.post(path, data=data, headers=headers)


async def _names(db: AsyncDatabaseManager) -> set[str]:
    """Read the accounts left.

    Args:
        db (AsyncDatabaseManager): The database.

    Returns:
        set[str]: Their names.
    """
    async with db.get_session_context() as session:
        return set((await session.scalars(select(RefAccount.name))).all())


@pytest.mark.parametrize("scoped", [False, True])
async def test_detail_delete_returns_to_the_row_with_the_reason(
    db: AsyncDatabaseManager, scoped: bool, caplog: pytest.LogCaptureFixture
) -> None:
    options: dict[str, Any] = (
        {"row_scope": lambda _principal, _admin: RefAccount.name.is_not(None)}
        if scoped
        else {}
    )
    client, _, ids = await _panel(db, **options)
    row = f"/admin/m/{_SLUG}/{ids['used']}"
    with caplog.at_level(logging.WARNING):
        answer = await _post(client, row, f"{row}/delete")
    assert answer.status_code == 200
    assert answer.url.path == row
    assert _REFERENCED in answer.text
    assert "tempest-admin-flash--error" in answer.text
    assert await _names(db) == {"used", "free"}
    record = next(r for r in caplog.records if "Admin delete of" in r.message)
    assert record.levelno == logging.WARNING
    assert record.exc_info is None


@pytest.mark.parametrize("scoped", [False, True])
async def test_bulk_delete_removes_what_it_can(
    db: AsyncDatabaseManager, scoped: bool
) -> None:
    options: dict[str, Any] = (
        {"row_scope": lambda _principal, _admin: RefAccount.name.is_not(None)}
        if scoped
        else {}
    )
    client, _, ids = await _panel(db, **options)
    page = f"/admin/m/{_SLUG}/"
    answer = await _post(
        client, page, f"{page}bulk", action="delete", ids=[ids["used"], ids["free"]]
    )
    assert answer.status_code == 200
    assert "1 row deleted. 1 row was not deleted." in answer.text
    assert _REFERENCED in answer.text
    assert "tempest-admin-flash--warning" in answer.text
    assert await _names(db) == {"used"}


async def test_json_caller_gets_409(db: AsyncDatabaseManager) -> None:
    client, _, ids = await _panel(db)
    row = f"/admin/m/{_SLUG}/{ids['used']}"
    page = f"/admin/m/{_SLUG}/"
    headers = {"Accept": "application/json"}
    single = await _post(client, row, f"{row}/delete", headers=headers)
    bulk = await _post(
        client,
        page,
        f"{page}bulk",
        action="delete",
        ids=[ids["used"], ids["free"]],
        headers=headers,
    )
    for answer, deleted in ((single, 0), (bulk, 1)):
        assert answer.status_code == 409
        body = answer.json()
        assert body["code"] == "ROW_STILL_REFERENCED"
        assert body["details"] == {"deleted": deleted, "blocked": 1, "tables": []}


async def test_inline_delete_shows_the_reason(db: AsyncDatabaseManager) -> None:
    client, _, ids = await _panel(db)
    owner = f"/admin/m/{_OWNER}/{ids['owner']}"
    answer = await _post(
        client,
        owner,
        f"{owner}/inlines/{_SLUG}",
        **{
            f"row.{ids['used']}.name": "used",
            f"row.{ids['used']}.__delete": "true",
        },
    )
    assert answer.status_code == 400
    assert _REFERENCED in answer.text
    assert await _names(db) == {"used", "free"}


async def test_the_repository_refuses_in_its_own_words(
    db: AsyncDatabaseManager,
) -> None:
    client, _, ids = await _panel(db, repository_class=KeepingRepository)
    row = f"/admin/m/{_SLUG}/{ids['free']}"
    answer = await _post(client, row, f"{row}/delete")
    assert answer.status_code == 200
    assert "Close the account first." in answer.text


async def test_postgres_names_the_table(db: AsyncDatabaseManager) -> None:
    """The driver's sentence, as Postgres writes it, carries the table."""
    message = (
        'update or delete on table "admin_ref_account" violates foreign key '
        'constraint "fk_entry" on table "admin_ref_entry"\n'
        'DETAIL:  Key (id)=(1) is still referenced from table "admin_ref_entry".'
    )
    async with db.get_session_context() as session:
        with pytest.raises(_DeleteRefusedError) as refused:
            async with refusing_referenced(session, RefAccount):
                raise IntegrityError("DELETE FROM x", {}, Exception(message))
    assert refused.value.text("en").endswith("still referenced by admin_ref_entry.")


async def test_another_violation_is_not_taken_for_it(
    db: AsyncDatabaseManager,
) -> None:
    async with db.get_session_context() as session:
        with pytest.raises(IntegrityError):
            async with refusing_referenced(session, RefAccount):
                raise IntegrityError(
                    "INSERT INTO x", {}, Exception("UNIQUE constraint failed: x.y")
                )
