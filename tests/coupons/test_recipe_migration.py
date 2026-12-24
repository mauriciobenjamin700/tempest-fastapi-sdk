"""The migration printed in the recipe builds the tables the models map.

Compared with the options the SDK's ``env.py`` uses, so a service that
copied the recipe gets no difference from ``alembic check``. Alembic
matches a ``CHECK`` by name only; its text is compared here.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import Column, MetaData, Table, Uuid, inspect

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.coupons import make_coupon_model, make_coupon_redemption_model
from tempest_fastapi_sdk.db import type_bound_check_include_object
from tests.coupons._app import TABLES as FIXTURE_TABLES

RECIPES: Path = Path(__file__).parents[2] / "docs" / "recipes"
TABLES: tuple[str, ...] = ("coupons", "coupon_redemptions")


@pytest.fixture(scope="module")
def models() -> Iterator[MetaData]:
    """Copy the default tables to a metadata of their own.

    The names are the recipe's, ``users`` included, and would otherwise
    stay in the metadata every other test shares.

    Yields:
        MetaData: ``users`` and the two coupon tables.
    """
    metadata = MetaData(naming_convention=BaseModel.metadata.naming_convention)
    Table("users", metadata, Column("id", Uuid(), primary_key=True))
    for model in (
        make_coupon_model(class_name="_RecipeCoupon"),
        make_coupon_redemption_model(class_name="_RecipeRedemption"),
    ):
        table = model.__table__
        assert isinstance(table, Table)
        table.to_metadata(metadata)
        BaseModel.metadata.remove(table)
    yield metadata


def _migration(page: str) -> dict[str, Any]:
    """Run the module printed on a page.

    Args:
        page (str): File name of the recipe.

    Returns:
        dict[str, Any]: Its globals, ``upgrade`` and ``downgrade`` included.
    """
    blocks = (RECIPES / page).read_text(encoding="utf-8").split("```python\n")
    (source,) = [block for block in blocks if "def upgrade()" in block]
    namespace: dict[str, Any] = {}
    exec(source.split("```", 1)[0], namespace)
    return namespace


def _checks(connection: Any) -> dict[str, set[tuple[str | None, str]]]:
    """Read the ``CHECK`` constraints of the coupon tables.

    Args:
        connection (Any): A sync connection.

    Returns:
        dict[str, set[tuple[str | None, str]]]: Name and text, by table.
    """
    inspector = inspect(connection)
    return {
        table: {
            (check["name"], check["sqltext"])
            for check in inspector.get_check_constraints(table)
        }
        for table in TABLES
    }


@pytest.mark.parametrize("page", ["coupons.md", "coupons.en.md"])
async def test_it_builds_what_the_models_map(
    db: AsyncDatabaseManager, models: MetaData, page: str
) -> None:
    """Same columns, indexes and checks; and it can be undone and redone.

    Each step gets a context of its own, as each ``alembic`` command does:
    Alembic remembers per context which PostgreSQL types it has created.
    """
    migration = _migration(page)

    def context(connection: Any) -> MigrationContext:
        return MigrationContext.configure(
            connection,
            opts={
                "target_metadata": models,
                "compare_type": True,
                "compare_server_default": True,
                "include_object": type_bound_check_include_object(models),
            },
        )

    def step(connection: Any, name: str) -> None:
        with Operations.context(context(connection)):
            migration[name]()

    def migrate(connection: Any) -> list[Any]:
        BaseModel.metadata.drop_all(connection, tables=FIXTURE_TABLES)
        models.tables["users"].create(connection)
        for name in ("upgrade", "downgrade", "upgrade"):
            step(connection, name)
        difference: list[Any] = compare_metadata(context(connection), models)
        migrated = _checks(connection)
        step(connection, "downgrade")
        models.create_all(connection)
        assert migrated == _checks(connection)
        models.drop_all(connection)
        return difference

    async with db.engine.begin() as connection:
        assert await connection.run_sync(migrate) == []
