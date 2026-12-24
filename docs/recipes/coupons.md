---
description: "Use para dar desconto por cupom, percentual ou fixo, com validade, limite total e por usuário; contém consulta, resgate sob concorrência, devolução e migração."
---

# Cupom de desconto

O cliente digita `WELCOME10` e espera 10% de desconto. A conta é simples; o
difícil é o limite. Se você confere "ainda tem uso?" e só depois grava, dois
clientes no mesmo segundo levam o último uso.

O módulo `tempest_fastapi_sdk.coupons` separa as duas coisas:

- **`evaluate`** responde a tela: quanto desconta, ou por que não vale. Não gasta
  nada e não levanta exceção por regra de negócio;
- **`claim`** gasta o uso, dentro da transação da compra, com a linha do cupom
  travada e todas as regras conferidas de novo;
- **`release`** devolve o uso quando a compra expira ou é cancelada.

!!! info "Sem extra"
    O módulo usa só o núcleo do SDK. Dinheiro é em centavos inteiros e
    percentual é em pontos-base: `1000` é 10%.

## O exemplo inteiro

Copie para `main.py`. Ele usa SQLite, cria as tabelas e um cupom, e aceita o
usuário por header.

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import (
    AsyncDatabaseManager,
    BaseModel,
    BaseRepository,
    register_exception_handlers,
)
from tempest_fastapi_sdk.coupons import (
    BaseCouponModel,
    CouponDiscountKindEnum,
    CouponService,
    make_coupon_model,
    make_coupon_redemption_model,
    make_coupons_router,
)
from tempest_fastapi_sdk.db import BaseUserModel, transaction


class UserModel(BaseUserModel):
    __tablename__ = "users"


CouponModel = make_coupon_model()
CouponRedemptionModel = make_coupon_redemption_model()

db: AsyncDatabaseManager = AsyncDatabaseManager("sqlite+aiosqlite:///./app.db")


def build_coupons(session: AsyncSession) -> CouponService[BaseCouponModel]:
    return CouponService(
        coupons=BaseRepository(session, model=CouponModel),
        redemptions=BaseRepository(session, model=CouponRedemptionModel),
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await db.connect()
    async with db.engine.begin() as connection:
        await connection.run_sync(BaseModel.metadata.create_all)
    yield
    await db.disconnect()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with db.get_session_context() as session:
        yield session


async def current_user_id(x_user_id: UUID = Header()) -> UUID:
    return x_user_id


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.include_router(
    make_coupons_router(
        service_factory=build_coupons,
        session_factory=get_session,
        current_user_id=current_user_id,
    )
)


@app.post("/demo/setup")
async def setup() -> dict[str, UUID]:
    async with db.get_session_context() as session:
        user = UserModel(email=f"{uuid4()}@example.com", hashed_password="demo")
        session.add(user)
        session.add(
            CouponModel(
                code="WELCOME10",
                discount_kind=CouponDiscountKindEnum.PERCENT.value,
                discount_value=1000,
                max_redemptions=100,
                max_redemptions_per_user=1,
            )
        )
        await session.flush()
        user_id: UUID = user.id
    return {"user_id": user_id}


@app.post("/demo/orders")
async def buy(user_id: UUID, code: str) -> dict[str, UUID | int]:
    order_id = uuid4()
    price_cents = 5000
    async with db.get_session_context() as session, transaction(session):
        redemption = await build_coupons(session).claim(
            code,
            user_id=user_id,
            reference_id=order_id,
            amount_cents=price_cents,
        )
        total_cents: int = redemption.total_cents
    return {"order_id": order_id, "total_cents": total_cents}
```

Rode e experimente:

```bash
uv run uvicorn main:app

curl -X POST localhost:8000/demo/setup
# {"user_id":"2f1b..."}

curl -X POST localhost:8000/api/coupons/quote \
  -H "X-User-Id: 2f1b..." -H "Content-Type: application/json" \
  -d '{"code": "welcome10", "amount_cents": 5000}'
```

```json
{
  "code": "WELCOME10",
  "amount_cents": 5000,
  "discount_cents": 500,
  "total_cents": 4500,
  "currency": "BRL",
  "rejection": null
}
```

Compre com `POST /demo/orders?user_id=2f1b...&code=WELCOME10` e consulte de novo:
a resposta continua `200`, agora com `"rejection": "USER_LIMIT_REACHED"` e
desconto zero. A tela mostra o motivo ao lado do campo. Tentar comprar outra vez
devolve `409` com o mesmo motivo em `details`.

!!! warning "A consulta não reserva"
    Entre a consulta e a compra, outra pessoa pode levar o último uso. Por isso o
    `claim` confere tudo de novo, e o preço que ele recebe é o que o servidor
    calculou, nunca o que o cliente mandou.

## Gastar o uso junto com a compra

O `claim` participa da transação de quem chama. Se o pedido falhar depois, o uso
volta sozinho. Se o cupom for recusado, só o `claim` é desfeito, então dá para
capturar e vender pelo preço cheio no mesmo bloco:

```python
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.db import transaction
from tempest_fastapi_sdk.exceptions import CouponRejectedException

from src.api.dependencies.services import build_coupons
from src.db.models import OrderModel


async def create_order(
    session: AsyncSession, user_id: UUID, price_cents: int, code: str | None
) -> OrderModel:
    """Create the order, with the discount when the coupon still applies."""
    orders = BaseRepository(session, model=OrderModel)
    async with transaction(session):
        order = await orders.add(OrderModel(user_id=user_id, total_cents=price_cents))
        if code is not None:
            try:
                redemption = await build_coupons(session).claim(
                    code,
                    user_id=user_id,
                    reference_id=order.id,
                    amount_cents=price_cents,
                )
                order.total_cents = redemption.total_cents
            except CouponRejectedException:
                order.coupon_refused = True
    return order


async def cancel_order(session: AsyncSession, order: OrderModel) -> None:
    """Cancel the order and give the coupon use back."""
    async with transaction(session):
        order.is_active = False
        await build_coupons(session).release(order.id)
```

`reference_id` é a sua compra, e é ela que torna as chamadas repetíveis:

- `claim` de novo para a mesma compra devolve o primeiro resgate e não gasta
  outro uso;
- `release` de novo devolve `False` e não devolve dois usos;
- uma compra tem **um** cupom por vez. Trocar o cupom, ou mudar o preço, pede um
  `release` antes; sem ele o `claim` levanta `CouponReferenceConflictException`.

!!! tip "Resgate perto do fim da transação"
    A linha do cupom fica travada até a transação terminar. Duas compras com o
    mesmo cupom esperam uma pela outra, então não chame um gateway de pagamento
    entre o `claim` e o commit.

## Criar cupons

Um cupom é uma linha na sua tabela. O painel admin ou uma rota sua criam:

```python
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.coupons import CouponDiscountKindEnum

from src.db.models import CouponModel


async def create_campaign(session: AsyncSession) -> None:
    """Create a percentage coupon and a fixed one."""
    coupons = BaseRepository(session, model=CouponModel)
    await coupons.add(
        CouponModel(
            code="NATAL",
            discount_kind=CouponDiscountKindEnum.PERCENT.value,
            discount_value=1250,
            starts_at=datetime(2026, 12, 1, tzinfo=UTC),
            ends_at=datetime(2026, 12, 26, tzinfo=UTC),
            max_redemptions=500,
            max_redemptions_per_user=1,
        )
    )
    await coupons.add(
        CouponModel(
            code="MENOS15",
            discount_kind=CouponDiscountKindEnum.FIXED.value,
            discount_value=1500,
        )
    )
```

| Coluna | Efeito |
| --- | --- |
| `code` | guardado sem espaço nas pontas e em maiúsculas; a busca faz o mesmo |
| `discount_value` | pontos-base no `PERCENT`, centavos no `FIXED` |
| `currency` | só vale para o `FIXED`; o padrão é `BRL` |
| `starts_at`, `ends_at` | o cupom vale a partir do primeiro e **antes** do segundo |
| `max_redemptions`, `max_redemptions_per_user` | `None` é sem limite |
| `redeemed_count` | usos gastos agora; quem escreve é o serviço |
| `is_active` | desliga o cupom sem perder o histórico |

Percentual arredonda para baixo: 10% de 99 centavos dá 9. O desconto nunca passa
do preço, e o banco tem um `CHECK` para a faixa do percentual e outro para o
desconto contra o preço.

## Para que o cupom vale

Produto, plano, evento, primeira compra: isso é do seu domínio. Passe uma regra,
que roda por último, na consulta e de novo no resgate:

```python
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseRepository
from tempest_fastapi_sdk.coupons import (
    BaseCouponModel,
    CouponPurchase,
    CouponRejectionEnum,
    CouponService,
    make_coupon_redemption_model,
)


class PlanCouponModel(BaseCouponModel):
    """A coupon restricted to one plan."""

    __tablename__ = "coupons"

    plan: Mapped[str | None] = mapped_column(String(32), default=None)


PlanRedemptionModel = make_coupon_redemption_model()


async def covers_plan(
    session: AsyncSession, coupon: PlanCouponModel, purchase: CouponPurchase, /
) -> str | None:
    """Refuse a coupon of another plan."""
    if coupon.plan in (None, purchase.context.get("plan")):
        return None
    return CouponRejectionEnum.OUT_OF_SCOPE


def build_coupons(session: AsyncSession) -> CouponService[PlanCouponModel]:
    """Build the service with the project's rule."""
    return CouponService(
        coupons=BaseRepository(session, model=PlanCouponModel),
        redemptions=BaseRepository(session, model=PlanRedemptionModel),
        rule=covers_plan,
    )
```

`context` é o que você passa sobre a compra: `claim(..., context={"plan": "annual"})`.
A regra devolve `None` quando vale, ou o motivo. O motivo pode ser uma palavra
sua, e ela chega igual ao `rejection`.

!!! danger "Limite de tentativas na rota de consulta"
    A resposta diz se um código existe. Sem limite, alguém testa códigos até
    acertar. Monte a rota atrás do
    [rate limit](http.md) do SDK.

## O que os testes provam

Os testes de concorrência ficam em `tests/coupons/test_concurrency.py`: doze
compradores, cada um na sua conexão, disputam o último uso. Rode
`uv run pytest tests/coupons -m docker` para vê-los contra um PostgreSQL real,
onde um passa e onze são recusados. O mesmo arquivo tem um controle que confere
antes e grava depois: ali o último uso é vendido mais de uma vez.

!!! warning "SQLite não prova a concorrência"
    O SQLite deixa um escritor por vez no arquivo inteiro e não tem trava de
    linha. O teste passa nele, mas isso não diz nada sobre a trava do PostgreSQL.
    Se o seu serviço roda em PostgreSQL, teste a disputa em PostgreSQL.

## A migração

São duas tabelas. `tempest db revision -m "coupons"` gera a partir dos seus
models:

```python
from typing import Any

import sqlalchemy as sa
from alembic import op

from tempest_fastapi_sdk.db import UtcDateTime


def _base_columns() -> list[sa.Column[Any]]:
    """Return the columns every BaseModel table has."""
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            UtcDateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    """Create the coupons and their redemptions."""
    op.create_table(
        "coupons",
        *_base_columns(),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("discount_kind", sa.String(length=16), nullable=False),
        sa.Column("discount_value", sa.Integer(), nullable=False),
        sa.Column(
            "currency", sa.String(length=3), server_default="BRL", nullable=False
        ),
        sa.Column("starts_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("ends_at", UtcDateTime(timezone=True), nullable=True),
        sa.Column("max_redemptions", sa.Integer(), nullable=True),
        sa.Column("max_redemptions_per_user", sa.Integer(), nullable=True),
        sa.Column(
            "redeemed_count", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.CheckConstraint(
            "discount_value > 0 AND "
            "(discount_kind <> 'percent' OR discount_value <= 10000)",
            name="ck_coupons_discount_value_range",
        ),
        sa.CheckConstraint(
            "redeemed_count >= 0", name="ck_coupons_redeemed_count_positive"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_coupons"),
        sa.UniqueConstraint("code", name="uq_coupons_code"),
    )
    op.create_table(
        "coupon_redemptions",
        *_base_columns(),
        sa.Column("coupon_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("reference_id", sa.String(length=64), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("discount_cents", sa.Integer(), nullable=False),
        sa.Column("released_at", UtcDateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "discount_cents >= 0 AND discount_cents <= amount_cents",
            name="ck_coupon_redemptions_discount_within_amount",
        ),
        sa.ForeignKeyConstraint(["coupon_id"], ["coupons.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_coupon_redemptions"),
    )
    op.create_index(
        "uq_coupon_redemptions_live_reference_id",
        "coupon_redemptions",
        ["reference_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
        sqlite_where=sa.text("released_at IS NULL"),
    )
    op.create_index(
        "ix_coupon_redemptions_coupon_id_user_id",
        "coupon_redemptions",
        ["coupon_id", "user_id"],
    )
    op.create_index(
        "ix_coupon_redemptions_user_id", "coupon_redemptions", ["user_id"]
    )


def downgrade() -> None:
    """Drop both tables."""
    op.drop_table("coupon_redemptions")
    op.drop_table("coupons")
```

!!! tip "Chave inteira"
    Se o `id` do seu usuário é inteiro, passe `user_id_type=int` ao
    `make_coupon_redemption_model`.

## Recap

- `evaluate` para a tela, `claim` para a compra, `release` para o cancelamento.
- O limite é conferido com a linha travada, na transação de quem chama.
- `reference_id` faz `claim` e `release` poderem ser repetidos.
- O escopo é uma função sua; o motivo dela chega ao cliente.

Referência completa em
[`tempest_fastapi_sdk.coupons`](../reference/integrations-payments/coupons.md).
