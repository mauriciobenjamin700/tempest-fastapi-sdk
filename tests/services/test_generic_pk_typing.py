"""Static-typing consumer tests for generic ``PrimaryKeyT`` across CRUD layers.

Proves that ``BaseService``, ``BaseController``, ``TenantScopedRepository``
and ``StoredFileServiceMixin`` enforce the entity primary-key type under
``mypy --strict``:

- With ``int`` PK, ``service.get_by_id(1)``, ``service.update(1, ...)``,
  ``service.delete(1)``, ``controller.get_by_id(1)``,
  ``controller.update(1, ...)``, ``controller.delete(1)``,
  ``tenant_repo.get_by_id(1)``, ``tenant_repo.delete(1)``,
  ``tenant_repo.delete_batch([1])`` and ``file_service.set_file(1, ...)`` /
  ``clear_file(1, ...)`` pass, while ``uuid4()`` is rejected.
- Without the extra subscript argument, existing ``BaseService[Repo, Resp]``,
  ``BaseService[Repo, Resp, Upd]``, ``BaseController[Svc]``,
  ``BaseController[Svc, Resp]``, ``BaseController[Svc, Resp, Upd]``,
  ``TenantScopedRepository[Model]``, ``TenantScopedRepository[Model, Resp]``
  and ``StoredFileServiceMixin[Model]`` keep defaulting to ``UUID`` and reject
  ``int``.
- ``TenantScopedRepository.tenant_id`` stays ``UUID`` even when the entity PK
  is ``int``.
"""

from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT: Path = Path(__file__).resolve().parents[2]
ERROR_LINE: re.Pattern[str] = re.compile(r":(\d+): error: .*\[([a-z-]+)\]$")

TYPING_SNIPPET: str = """\
from typing import Any
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy import String, Uuid
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from tempest_fastapi_sdk import (
    BaseController,
    BaseModel,
    BaseRepository,
    BaseResponseSchema,
    BaseSchema,
    BaseService,
)
from tempest_fastapi_sdk.db import (
    IntegerPrimaryKeyMixin,
    NaiveTimestampMixin,
    TenantScopedRepository,
)
from tempest_fastapi_sdk.schemas import PrimaryKeySchemaMixin, TimestampSchemaMixin
from tempest_fastapi_sdk.services import StoredFileServiceMixin


class LegacyBase(DeclarativeBase):
    pass


class OrderModel(IntegerPrimaryKeyMixin, NaiveTimestampMixin, LegacyBase):
    __tablename__ = "consumer_order_pk_typing"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    attachment: Mapped[str | None] = mapped_column(String(128), nullable=True)


class OrderResponseSchema(PrimaryKeySchemaMixin[int], TimestampSchemaMixin):
    code: str


class OrderUpdateSchema(BaseSchema):
    code: str | None = None


class OrderRepository(BaseRepository[OrderModel, OrderResponseSchema, int]):
    pass


class TenantOrderRepository(
    TenantScopedRepository[OrderModel, OrderResponseSchema, int]
):
    pass


class OrderService(
    BaseService[OrderRepository, OrderResponseSchema, OrderUpdateSchema, int],
    StoredFileServiceMixin[OrderModel, int],
):
    pass


class OrderController(
    BaseController[OrderService, OrderResponseSchema, OrderUpdateSchema, int]
):
    pass


class OverridingOrderController(
    BaseController[OrderService, OrderResponseSchema, OrderUpdateSchema, int]
):
    async def get_by_id(self, id: int) -> OrderResponseSchema:
        return await super().get_by_id(id)


class WidgetModel(BaseModel):
    tenant_id: Mapped[UUID] = mapped_column(Uuid(), nullable=False)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    attachment: Mapped[str | None] = mapped_column(String(128), nullable=True)


class WidgetResponseSchema(BaseResponseSchema):
    name: str


class WidgetUpdateSchema(BaseSchema):
    name: str | None = None


class WidgetRepository(BaseRepository[WidgetModel, WidgetResponseSchema]):
    pass


class TenantWidgetRepository(TenantScopedRepository[WidgetModel]):
    pass


class TenantWidgetResponseRepository(
    TenantScopedRepository[WidgetModel, WidgetResponseSchema]
):
    pass


class WidgetServiceTwo(BaseService[WidgetRepository, WidgetResponseSchema]):
    pass


class WidgetServiceThree(
    BaseService[WidgetRepository, WidgetResponseSchema, WidgetUpdateSchema],
    StoredFileServiceMixin[WidgetModel],
):
    pass


class WidgetControllerOne(BaseController[WidgetServiceThree]):
    pass


class WidgetControllerTwo(BaseController[WidgetServiceTwo, WidgetResponseSchema]):
    pass


class WidgetControllerThree(
    BaseController[WidgetServiceThree, WidgetResponseSchema, WidgetUpdateSchema]
):
    pass


async def use_int_pk(
    session: AsyncSession,
    service: OrderService,
    controller: OrderController,
    overriding_controller: OverridingOrderController,
    upload: UploadFile,
) -> None:
    tenant_repo: TenantOrderRepository = TenantOrderRepository(
        session, model=OrderModel, tenant_id=uuid4()
    )
    await service.get_by_id(1)
    await service.update(1, OrderUpdateSchema(code="A"))
    await service.delete(1)
    await service.set_file(1, upload, field="attachment")
    await service.clear_file(1, field="attachment")
    await controller.get_by_id(1)
    await controller.update(1, OrderUpdateSchema(code="B"))
    await controller.delete(1)
    await overriding_controller.get_by_id(1)
    await tenant_repo.get_by_id(1)
    await tenant_repo.delete(1)
    await tenant_repo.delete_batch([1, 2])

    await service.get_by_id(uuid4())
    await service.update(uuid4(), OrderUpdateSchema(code="A"))
    await service.delete(uuid4())
    await service.set_file(uuid4(), upload, field="attachment")
    await service.clear_file(uuid4(), field="attachment")
    await controller.get_by_id(uuid4())
    await controller.update(uuid4(), OrderUpdateSchema(code="B"))
    await controller.delete(uuid4())
    await tenant_repo.get_by_id(uuid4())
    await tenant_repo.delete(uuid4())
    await tenant_repo.delete_batch([uuid4()])


async def use_default_uuid_pk(
    session: AsyncSession,
    service_two: WidgetServiceTwo,
    service_three: WidgetServiceThree,
    controller_one: WidgetControllerOne,
    controller_two: WidgetControllerTwo,
    controller_three: WidgetControllerThree,
    upload: UploadFile,
) -> None:
    tenant_repo: TenantWidgetRepository = TenantWidgetRepository(
        session, model=WidgetModel, tenant_id=uuid4()
    )
    tenant_repo_resp: TenantWidgetResponseRepository = (
        TenantWidgetResponseRepository(session, model=WidgetModel, tenant_id=uuid4())
    )
    uid: UUID = uuid4()
    await service_two.get_by_id(uid)
    await service_three.get_by_id(uid)
    await service_three.update(uid, WidgetUpdateSchema(name="W"))
    await service_three.delete(uid)
    await service_three.set_file(uid, upload, field="attachment")
    await service_three.clear_file(uid, field="attachment")
    await controller_one.get_by_id(uid)
    await controller_two.get_by_id(uid)
    await controller_three.update(uid, WidgetUpdateSchema(name="W"))
    await controller_three.delete(uid)
    await tenant_repo.get_by_id(uid)
    await tenant_repo.delete(uid)
    await tenant_repo.delete_batch([uid])
    await tenant_repo_resp.delete(uid)

    await service_two.get_by_id(1)
    await service_three.update(1, WidgetUpdateSchema(name="W"))
    await service_three.delete(1)
    await service_three.set_file(1, upload, field="attachment")
    await service_three.clear_file(1, field="attachment")
    await controller_one.get_by_id(1)
    await controller_two.delete(1)
    await controller_three.update(1, WidgetUpdateSchema(name="W"))
    await controller_three.delete(1)
    await tenant_repo.get_by_id(1)
    await tenant_repo.delete(1)
    await tenant_repo.delete_batch([1])
    await tenant_repo_resp.delete(1)
    bad_tenant: Any = TenantOrderRepository(session, model=OrderModel, tenant_id=1)
    _ = bad_tenant
"""


def _expected_error_lines(source: str) -> set[tuple[int, str]]:
    """Locate the mismatched key calls in :data:`TYPING_SNIPPET`.

    Args:
        source (str): The consumer snippet source.

    Returns:
        set[tuple[int, str]]: Pairs of ``(line_number, error_code)`` that
        ``mypy --strict`` must report.
    """
    mismatched_patterns: tuple[str, ...] = (
        "(uuid4()",
        "([uuid4()])",
        "(1)",
        "(1,",
        "([1])",
        "tenant_id=1",
    )
    expected: set[tuple[int, str]] = set()
    in_int_section: bool = False
    in_uuid_section: bool = False
    for lineno, raw_line in enumerate(source.splitlines(), start=1):
        line: str = raw_line.strip()
        if line.startswith("async def use_int_pk"):
            in_int_section = True
            in_uuid_section = False
        elif line.startswith("async def use_default_uuid_pk"):
            in_int_section = False
            in_uuid_section = True
        if in_int_section and any(pat in line for pat in ("(uuid4()", "([uuid4()])")):
            code = "list-item" if "[uuid4()]" in line else "arg-type"
            expected.add((lineno, code))
        if in_uuid_section and any(
            pat in line for pat in ("(1)", "(1,", "([1])", "tenant_id=1")
        ):
            code = "list-item" if "[1]" in line else "arg-type"
            expected.add((lineno, code))
    assert len(expected) == 25
    assert mismatched_patterns
    return expected


def test_type_checker_binds_generic_pk_across_layers(tmp_path: Path) -> None:
    """``int`` PK rejects ``UUID``, default ``UUID`` rejects ``int`` across all layers.

    Args:
        tmp_path (Path): pytest's per-test temporary directory.
    """
    mypy_api = pytest.importorskip("mypy.api", reason="mypy is a dev-group dependency")
    module: Path = tmp_path / "consumer_generic_pk_layers.py"
    module.write_text(TYPING_SNIPPET, encoding="utf-8")
    digest: str = hashlib.sha256(str(ROOT).encode("utf-8")).hexdigest()[:12]
    cache: Path = Path(tempfile.gettempdir()) / f"tempest-mypy-{digest}-layers-pk"
    stdout, _stderr, _status = mypy_api.run(
        [
            str(module),
            "--strict",
            "--no-error-summary",
            "--hide-error-context",
            "--no-color-output",
            "--show-error-codes",
            "--cache-dir",
            str(cache),
            "--python-executable",
            sys.executable,
        ]
    )
    found: set[tuple[int, str]] = set()
    for line in stdout.splitlines():
        match = ERROR_LINE.search(line)
        if match is not None:
            found.add((int(match.group(1)), match.group(2)))
    assert found == _expected_error_lines(TYPING_SNIPPET), stdout
