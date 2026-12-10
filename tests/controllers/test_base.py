"""Tests for tempest_fastapi_sdk.controllers.BaseController."""

from collections.abc import AsyncGenerator
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk import (
    BaseController,
    BaseModel,
    BaseRepository,
    BaseResponseSchema,
    BaseSchema,
    BaseService,
    NotFoundException,
)
from tempest_fastapi_sdk.db import IntegerPrimaryKeyMixin, NaiveTimestampMixin
from tempest_fastapi_sdk.schemas import PrimaryKeySchemaMixin, TimestampSchemaMixin


class Gadget(BaseModel):
    __tablename__ = "gadget_for_controller_test"

    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


class GadgetResponse(BaseResponseSchema):
    name: str


class GadgetUpdate(BaseSchema):
    name: str | None = None


class GadgetRepository(BaseRepository[Gadget]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=Gadget)

    def map_to_response(self, instance: Gadget) -> GadgetResponse:
        return GadgetResponse(
            id=instance.id,
            is_active=instance.is_active,
            created_at=instance.created_at,
            updated_at=instance.updated_at,
            name=instance.name,
        )


class GadgetService(BaseService[GadgetRepository, GadgetResponse, GadgetUpdate]):
    pass


class GadgetController(BaseController[GadgetService, GadgetResponse, GadgetUpdate]):
    pass


@pytest.fixture
def controller(session: AsyncSession) -> GadgetController:
    return GadgetController(GadgetService(GadgetRepository(session)))


class TestBaseController:
    async def test_list_passes_through(self, controller: GadgetController) -> None:
        await controller.service.repository.add(Gadget(name="alpha"))
        items = await controller.list()
        assert len(items) == 1
        assert items[0].name == "alpha"

    async def test_get_by_id_passes_through(self, controller: GadgetController) -> None:
        created = await controller.service.repository.add(Gadget(name="beta"))
        result = await controller.get_by_id(created.id)
        assert result.name == "beta"

    async def test_get_by_id_missing_raises(self, controller: GadgetController) -> None:
        with pytest.raises(NotFoundException):
            await controller.get_by_id(uuid4())

    async def test_paginate_passes_through(self, controller: GadgetController) -> None:
        await controller.service.repository.add_all(
            [Gadget(name=f"g{i}") for i in range(2)]
        )
        result = await controller.paginate(page=1, page_size=10)
        assert result["total"] == 2

    async def test_count_passes_through(self, controller: GadgetController) -> None:
        await controller.service.repository.add(Gadget(name="single"))
        assert await controller.count() == 1

    async def test_update_passes_through(self, controller: GadgetController) -> None:
        created = await controller.service.repository.add(Gadget(name="before"))
        result = await controller.update(created.id, GadgetUpdate(name="after"))
        assert result.name == "after"

    async def test_delete_passes_through(self, controller: GadgetController) -> None:
        created = await controller.service.repository.add(Gadget(name="gone"))
        await controller.delete(created.id)
        assert await controller.count() == 0


class _IntControllerBase(DeclarativeBase):
    """Isolated declarative base for integer-PK controller tests."""


class IntGadget(IntegerPrimaryKeyMixin, NaiveTimestampMixin, _IntControllerBase):
    """Foreign integer-keyed model for controller tests."""

    __tablename__ = "int_gadget_for_controller_test"

    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)


class IntGadgetResponse(PrimaryKeySchemaMixin[int], TimestampSchemaMixin):
    """Response schema for integer-keyed gadget rows."""

    name: str


class IntGadgetUpdate(BaseSchema):
    """Update schema for integer-keyed gadget rows."""

    name: str | None = None


class IntGadgetRepository(BaseRepository[IntGadget, IntGadgetResponse, int]):
    """Integer-keyed gadget repository."""

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, model=IntGadget)

    def map_to_response(self, instance: IntGadget) -> IntGadgetResponse:
        return IntGadgetResponse.model_validate(instance)


class IntGadgetService(
    BaseService[IntGadgetRepository, IntGadgetResponse, IntGadgetUpdate, int]
):
    """Integer-keyed gadget service."""


class IntGadgetController(
    BaseController[IntGadgetService, IntGadgetResponse, IntGadgetUpdate, int]
):
    """Integer-keyed gadget controller."""


@pytest_asyncio.fixture
async def int_gadget_controller() -> AsyncGenerator[IntGadgetController, None]:
    """Build an integer-keyed controller over an isolated SQLite in-memory database."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(_IntControllerBase.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            yield IntGadgetController(IntGadgetService(IntGadgetRepository(session)))
    finally:
        await engine.dispose()


class TestBaseControllerIntegerPrimaryKey:
    """``BaseController`` pass-throughs over an integer-keyed service."""

    async def test_crud_passes_through_int_pk(
        self, int_gadget_controller: IntGadgetController
    ) -> None:
        """CRUD pass-through methods work with ``int`` primary keys."""
        created = await int_gadget_controller.service.repository.add(
            IntGadget(name="alpha")
        )
        assert created.id == 1

        fetched = await int_gadget_controller.get_by_id(1)
        assert (fetched.id, fetched.name) == (1, "alpha")

        listed = await int_gadget_controller.list()
        assert [item.id for item in listed] == [1]

        page = await int_gadget_controller.paginate(page=1, page_size=10)
        assert page["total"] == 1
        assert await int_gadget_controller.count() == 1

        updated = await int_gadget_controller.update(1, IntGadgetUpdate(name="beta"))
        assert (updated.id, updated.name) == (1, "beta")

        await int_gadget_controller.delete(1)
        assert await int_gadget_controller.count() == 0
        with pytest.raises(NotFoundException):
            await int_gadget_controller.get_by_id(1)
