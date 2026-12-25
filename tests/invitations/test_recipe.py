"""The recipe's application and migration do what the page says."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, MetaData, Table, Uuid

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.invitations import make_invitation_model
from tests.invitations._app import TABLES as FIXTURE_TABLES

RECIPES: Path = Path(__file__).parents[2] / "docs" / "recipes"
PAGES: tuple[str, ...] = ("invitations.md", "invitations.en.md")

DRIVER: str = """
from fastapi.testclient import TestClient

import main

sent: list[str] = []


async def send(to: str, *, subject: str, body: str) -> None:
    sent.append(body.rpartition("#token=")[2])


main.mailer.send = send
with TestClient(main.app) as client:
    headers = {"X-User-Id": client.post("/demo/setup").json()["admin_id"]}
    url = "/api/invitations"
    body = {"email": "Ana@example.com", "team": "Finance", "role": "approver"}

    assert client.post(url, json=body).status_code == 422
    created = client.post(url, json=body, headers=headers)
    assert created.status_code == 201, created.text
    assert set(created.json()) == {"id", "email", "status", "expires_at"}
    assert sent[0] not in created.text

    preview = client.post(url + "/preview", json={"token": sent[0]}).json()
    assert preview.pop("expires_at")
    assert preview == {"email": "ana@example.com", "payload": {"team": "Finance"}}

    invitation = url + "/" + created.json()["id"]
    assert client.post(invitation + "/reissue", headers=headers).status_code == 200
    stale = client.post(url + "/preview", json={"token": sent[0]})
    assert (stale.status_code, stale.json()["code"]) == (404, "INVITATION_NOT_FOUND")

    accept = {"token": sent[1], "password": "correct horse battery"}
    account = client.post(url + "/accept", json=accept)
    assert account.status_code == 201, account.text
    assert account.json()["role"] == "approver"
    member = {"X-User-Id": account.json()["id"]}
    assert client.get(url, headers=member).status_code == 403
    again = client.post(url + "/accept", json=accept)
    assert (again.status_code, again.json()["code"]) == (
        409,
        "INVITATION_ALREADY_ACCEPTED",
    )

    client.post(url, json=body, headers=headers)
    taken = client.post(url + "/accept", json={**accept, "token": sent[2]})
    assert (taken.status_code, taken.json()["code"]) == (409, "CONFLICT")
    pending = client.get(url, params={"status": "pending"}, headers=headers).json()
    assert pending["total"] == 1

    second = url + "/" + pending["items"][0]["id"]
    cancelled = client.post(second + "/cancel", headers=headers).json()
    assert cancelled["status"] == "cancelled"
    gone = client.post(url + "/preview", json={"token": sent[2]})
    assert (gone.status_code, gone.json()["code"]) == (410, "INVITATION_CANCELLED")
"""


def _block(page: str, marker: str) -> str:
    """Return the only ``python`` block of a page that holds ``marker``.

    Args:
        page (str): File name of the recipe.
        marker (str): Text only that block has.

    Returns:
        str: Its source.
    """
    blocks = (RECIPES / page).read_text(encoding="utf-8").split("```python\n")[1:]
    sources = [block.split("```", 1)[0] for block in blocks]
    (source,) = [source for source in sources if marker in source]
    return source


def test_the_application_runs(tmp_path: Path) -> None:
    """Invite, preview, resend, accept, refuse, list and cancel over HTTP.

    In a process of its own, because the page's tables are ``users`` and
    ``invitations`` and would stay in the metadata every other test shares.
    """
    first, second = (_block(page, "app = FastAPI(") for page in PAGES)
    assert first == second
    (tmp_path / "main.py").write_text(first, encoding="utf-8")
    (tmp_path / "drive.py").write_text(DRIVER, encoding="utf-8")

    ran = subprocess.run(
        [sys.executable, "drive.py"], cwd=tmp_path, capture_output=True, text=True
    )

    assert ran.returncode == 0, ran.stderr


@pytest.fixture(scope="module")
def models() -> Iterator[MetaData]:
    """Copy the default table to a metadata of its own.

    Yields:
        MetaData: ``users`` and ``invitations``.
    """
    metadata = MetaData(naming_convention=BaseModel.metadata.naming_convention)
    Table("users", metadata, Column("id", Uuid(), primary_key=True))
    table = make_invitation_model(class_name="_RecipeInvitation").__table__
    assert isinstance(table, Table)
    table.to_metadata(metadata)
    BaseModel.metadata.remove(table)
    yield metadata


@pytest.mark.parametrize("page", PAGES)
async def test_the_migration_builds_what_the_model_maps(
    db: AsyncDatabaseManager, models: MetaData, page: str
) -> None:
    """No difference for ``alembic check``; and it can be undone and redone."""
    migration: dict[str, Any] = {}
    exec(_block(page, "def upgrade()"), migration)

    def migrate(connection: Any) -> list[Any]:
        BaseModel.metadata.drop_all(connection, tables=FIXTURE_TABLES)
        models.tables["users"].create(connection)
        context = MigrationContext.configure(
            connection,
            opts={
                "target_metadata": models,
                "compare_type": True,
                "compare_server_default": True,
            },
        )
        with Operations.context(context):
            for name in ("upgrade", "downgrade", "upgrade"):
                migration[name]()
        difference: list[Any] = compare_metadata(context, models)
        models.drop_all(connection)
        return difference

    async with db.engine.begin() as connection:
        assert await connection.run_sync(migrate) == []
