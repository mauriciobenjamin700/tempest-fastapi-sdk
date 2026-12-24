"""One helper decides what a per-user table's foreign key looks like.

``user_id_type`` accepts ``UUID`` or ``int`` in every factory that takes it,
and the column must be the same whichever factory built it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from functools import partial
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import BigInteger, Integer, Uuid, delete, insert, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.coupons import make_coupon_model, make_coupon_redemption_model
from tempest_fastapi_sdk.db import make_device_token_model, user_id_column
from tempest_fastapi_sdk.legal import make_legal_acceptance_model
from tempest_fastapi_sdk.notifications import (
    make_notification_delivery_model,
    make_notification_model,
)
from tempest_fastapi_sdk.push import (
    DeviceRegistrationSchema,
    DeviceService,
    PushPlatformEnum,
)
from tests._postgres import postgres_server


class _IntUser(BaseModel):
    """A user table keyed by an auto-incrementing integer."""

    __tablename__ = "user_id_int_users"

    id: Mapped[int] = mapped_column(  # type: ignore[assignment]
        Integer, primary_key=True, autoincrement=True
    )


class _UuidUser(BaseModel):
    """A user table keyed by the SDK's default UUID."""

    __tablename__ = "user_id_uuid_users"


make_coupon_model(tablename="uid_coupons", class_name="_UidCoupon")

FACTORIES: dict[str, Callable[..., Any]] = {
    "make_coupon_redemption_model": partial(
        make_coupon_redemption_model, coupon_table="uid_coupons"
    ),
    "make_device_token_model": make_device_token_model,
    "make_notification_delivery_model": make_notification_delivery_model,
    "make_notification_model": make_notification_model,
    "make_legal_acceptance_model": make_legal_acceptance_model,
}
"""Every factory that takes ``user_id_type``, by name."""

INT_MODELS: dict[str, Any] = {
    name: factory(
        user_table="user_id_int_users",
        tablename=f"uid_int_{index}",
        class_name=f"_UidInt{index}",
        user_id_type=int,
    )
    for index, (name, factory) in enumerate(FACTORIES.items())
}

UUID_MODELS: dict[str, Any] = {
    name: factory(
        user_table="user_id_uuid_users",
        tablename=f"uid_uuid_{index}",
        class_name=f"_UidUuid{index}",
    )
    for index, (name, factory) in enumerate(FACTORIES.items())
}


class TestColumn:
    def test_types(self) -> None:
        """``UUID`` maps to ``Uuid`` and ``int`` to ``BigInteger``."""
        assert isinstance(user_id_column("users").column.type, Uuid)
        assert isinstance(
            user_id_column("users", user_id_type=int).column.type, BigInteger
        )

    def test_foreign_key_and_index(self) -> None:
        """The key targets ``<table>.id`` with the requested action."""
        column = user_id_column("people", ondelete="RESTRICT", index=False).column
        (key,) = column.foreign_keys

        assert key.target_fullname == "people.id"
        assert key.ondelete == "RESTRICT"
        assert column.nullable is False
        assert not column.index

    def test_other_types_are_refused(self) -> None:
        """A type that is not a user key fails when the model is built."""
        with pytest.raises(TypeError, match="UUID or int"):
            user_id_column("users", user_id_type=str)  # type: ignore[arg-type]


@pytest.mark.parametrize("name", sorted(FACTORIES))
class TestEveryFactory:
    def test_int(self, name: str) -> None:
        """``user_id_type=int`` reaches the mapped column."""
        column = INT_MODELS[name].__table__.c.user_id

        assert isinstance(column.type, BigInteger)
        assert column.nullable is False

    def test_uuid_is_the_default(self, name: str) -> None:
        """Without the parameter the column is the UUID it always was."""
        column = UUID_MODELS[name].__table__.c.user_id

        assert isinstance(column.type, Uuid)
        assert column.nullable is False


class TestDeviceServiceWithAnIntegerKey:
    async def test_register_list_and_unregister(self, session: AsyncSession) -> None:
        """The whole device flow works for a service keyed by integers."""
        user = _IntUser()
        session.add(user)
        await session.flush()
        repository: BaseRepository[Any] = BaseRepository(
            session, model=INT_MODELS["make_device_token_model"]
        )
        service: DeviceService[Any, int] = DeviceService(repository, [])

        row = await service.register(
            user.id,
            DeviceRegistrationSchema(token="t-1", platform=PushPlatformEnum.IOS),
        )

        assert row.user_id == user.id
        assert [d.token for d in await service.list_for_user(user.id)] == ["t-1"]
        assert await service.unregister("t-1", user_id=user.id + 1) is False
        assert await service.unregister("t-1", user_id=user.id) is True


@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    """Yield a PostgreSQL URL.

    Yields:
        str: An async SQLAlchemy URL.
    """
    with postgres_server("tempest-user-id-live", 55921) as url:
        yield url


@pytest.mark.docker
class TestPostgres:
    async def test_bigint_key_on_an_integer_primary_key(
        self, postgres_url: str
    ) -> None:
        """The ``BIGINT`` column references ``SERIAL`` and cascades."""
        engine = create_async_engine(postgres_url)
        device = INT_MODELS["make_device_token_model"].__table__
        tables = [_IntUser.__table__, device]
        try:
            async with engine.begin() as connection:
                await connection.run_sync(_drop_and_create, tables)
                user_id = await connection.scalar(
                    insert(_IntUser.__table__).returning(_IntUser.__table__.c.id)
                )
                await connection.execute(
                    insert(device).values(
                        id=uuid4(), user_id=user_id, token="t", platform="ios"
                    )
                )
                assert await connection.scalar(select(device.c.user_id)) == user_id
                await connection.execute(delete(_IntUser.__table__))
                assert (await connection.execute(select(device))).all() == []
                await connection.run_sync(_drop, tables)
        finally:
            await engine.dispose()

    async def test_the_wrong_type_is_refused_when_the_table_is_created(
        self, postgres_url: str
    ) -> None:
        """A UUID column cannot reference an integer key."""
        wrong = make_device_token_model(
            user_table="user_id_int_users",
            tablename="uid_wrong",
            class_name="_UidWrong",
            user_id_type=UUID,
        )
        engine = create_async_engine(postgres_url)
        try:
            with pytest.raises(DBAPIError, match="incompatible types"):
                async with engine.begin() as connection:
                    await connection.run_sync(
                        _drop_and_create, [_IntUser.__table__, wrong.__table__]
                    )
        finally:
            BaseModel.metadata.remove(wrong.__table__)
            await engine.dispose()


def _drop(connection: Any, tables: list[Any]) -> None:
    """Drop the given tables.

    Args:
        connection (Any): A sync connection.
        tables (list[Any]): The tables, parents first.
    """
    BaseModel.metadata.drop_all(connection, tables=tables)


def _drop_and_create(connection: Any, tables: list[Any]) -> None:
    """Recreate the given tables empty.

    Args:
        connection (Any): A sync connection.
        tables (list[Any]): The tables, parents first.
    """
    _drop(connection, tables)
    BaseModel.metadata.create_all(connection, tables=tables)
