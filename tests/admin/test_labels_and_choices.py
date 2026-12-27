"""Tests for ``AdminModel(labels=...)``, locale defaults and choices (#1307)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from enum import StrEnum

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.admin import (
    AdminModel,
    AdminSite,
    Inline,
    UserModelAuthBackend,
    make_admin_router,
)
from tempest_fastapi_sdk.db import BaseAuditLogModel, BaseUserModel
from tempest_fastapi_sdk.testing import admin_login

SECRET: str = "x" * 48


class OrderStatusEnum(StrEnum):
    PAID = "paid"
    PENDING = "pending"


class LabelAdminUser(BaseUserModel):
    __tablename__ = "label_admin_users"


class LabelOrder(BaseModel):
    __tablename__ = "label_orders"

    code: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[OrderStatusEnum] = mapped_column(
        SAEnum(OrderStatusEnum, native_enum=False),
        nullable=False,
        default=OrderStatusEnum.PENDING,
    )


class LabelOrderItem(BaseModel):
    __tablename__ = "label_order_items"

    order_id: Mapped[object] = mapped_column(
        ForeignKey("label_orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    sku: Mapped[str] = mapped_column(String(40), nullable=False)


class LabelOrderAudit(BaseAuditLogModel):
    __tablename__ = "label_order_audit"


@pytest.fixture
async def pt_panel() -> AsyncIterator[tuple[AsyncClient, AsyncDatabaseManager]]:
    db = AsyncDatabaseManager("sqlite+aiosqlite:///:memory:")
    await db.connect()
    await db.create_tables()
    async with db.get_session_context() as session:
        admin_user = LabelAdminUser(
            email="ops@example.com", hashed_password="", is_admin=True
        )
        admin_user.set_password("hunter2")
        order = LabelOrder(code="ORD-1", status=OrderStatusEnum.PAID)
        session.add_all([admin_user, order])
        await session.flush()
        session.add(LabelOrderItem(order_id=order.id, sku="SKU-99"))
        await session.commit()

    site = AdminSite(title="Painel", locale="pt-BR")
    site.register(
        AdminModel(
            LabelOrder,
            list_display=["code", "status", "is_active", "created_at"],
            list_filter=["status", "is_active"],
            choices={
                "status": [
                    (OrderStatusEnum.PAID.value, "Pago"),
                    (OrderStatusEnum.PENDING.value, "Pendente"),
                ]
            },
            labels={
                "code": "Código do pedido",
                "status": "Situação",
            },
            inlines=[Inline(LabelOrderItem, fk_field="order_id", label="Itens")],
            audit_model=LabelOrderAudit,
            can_import=True,
            bulk_edit_fields=["status"],
        )
    )
    site.register(
        AdminModel(
            LabelOrderItem,
            list_display=["sku"],
            labels={"sku": "Código SKU"},
        )
    )
    app = FastAPI()
    app.include_router(
        make_admin_router(
            site,
            db=db,
            auth_backend=UserModelAuthBackend(LabelAdminUser),
            secret_key=SECRET,
            cookie_secure=False,
        )
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        await admin_login(client, "ops@example.com", "hunter2")
        yield client, db
    await db.drop_tables()
    await db.disconnect()


class TestAdminModelLabelsAndChoices:
    def test_label_for_prefers_explicit_then_locale_default_then_humanize(self) -> None:
        cfg = AdminModel(LabelOrder, labels={"code": "Código"})
        assert cfg.label_for("code", locale="pt-BR") == "Código"
        assert cfg.label_for("created_at", locale="pt-BR") == "Criado em"
        assert cfg.label_for("updated_at", locale="pt-BR") == "Atualizado em"
        assert cfg.label_for("is_active", locale="pt-BR") == "Ativo"
        assert cfg.label_for("id", locale="pt-BR") == "ID"
        assert cfg.label_for("created_at", locale="en") == "Created at"
        assert cfg.label_for("status", locale="pt-BR") == "Status"

    async def test_list_headers_filters_and_enum_cells_use_labels_and_choices(
        self, pt_panel: tuple[AsyncClient, AsyncDatabaseManager]
    ) -> None:
        client, _ = pt_panel
        response = await client.get("/admin/m/label_orders/")

        assert response.status_code == 200
        html = response.text
        assert "Código do pedido" in html
        assert "Situação" in html
        assert "Criado em" in html
        assert "Ativo" in html
        assert "Is Active" not in html
        assert "Pago" in html
        assert ">Paid<" not in html

    async def test_detail_inline_and_form_use_model_and_child_labels(
        self, pt_panel: tuple[AsyncClient, AsyncDatabaseManager]
    ) -> None:
        client, db = pt_panel
        async with db.get_session_context() as session:
            from sqlalchemy import select

            order_id = await session.scalar(select(LabelOrder.id))
        detail = await client.get(f"/admin/m/label_orders/{order_id}")
        assert detail.status_code == 200
        assert "Código do pedido" in detail.text
        assert "Situação" in detail.text
        assert "Pago" in detail.text
        assert "Código SKU" in detail.text

        form = await client.get("/admin/m/label_orders/new")
        assert form.status_code == 200
        assert "Código do pedido" in form.text
        assert "Situação" in form.text
