"""The per-user bases narrowed to one key type (#1364)."""

from __future__ import annotations

import importlib
from uuid import UUID

import pytest
from sqlalchemy import BigInteger, Uuid
from sqlalchemy.orm import Mapped

from tempest_fastapi_sdk.db import BaseModel

PAIRS: list[tuple[str, str, str]] = [
    ("notifications", "BaseNotificationModel", "user_id"),
    ("notifications", "BaseNotificationDeliveryModel", "user_id"),
    ("coupons", "BaseCouponRedemptionModel", "user_id"),
    ("legal", "BaseLegalAcceptanceModel", "user_id"),
    ("invitations", "BaseInvitationModel", "invited_by"),
]


@pytest.mark.parametrize(("package", "base_name", "column"), PAIRS)
@pytest.mark.parametrize(
    ("prefix", "key_type", "sql_type"),
    [("BaseUUID", UUID, Uuid), ("BaseInt", int, BigInteger)],
)
def test_a_narrowed_base_maps_its_key(
    package: str,
    base_name: str,
    column: str,
    prefix: str,
    key_type: type,
    sql_type: type,
) -> None:
    """Cenário: o serviço herda da base do tipo de chave que usa.

    Esperado: a coluna sai com o tipo da chave e o modelo continua aceito onde
    o SDK pede a base larga.
    """
    module = importlib.import_module(f"tempest_fastapi_sdk.{package}")
    base = getattr(module, base_name)
    name = base_name.replace("Base", prefix, 1)
    narrowed: type[BaseModel] = getattr(module, name)
    optional = column == "invited_by"
    expected = f"{key_type.__name__} | None" if optional else key_type.__name__
    model = type(
        f"{name}Case",
        (narrowed,),
        {"__tablename__": f"case_{name.lower()}", "__module__": __name__},
    )

    assert name in module.__all__
    assert issubclass(model, base)
    assert narrowed.__annotations__[column] in (
        f"Mapped[{expected}]",
        Mapped[expected],
    )
    mapped = model.__table__.c[column]
    assert isinstance(mapped.type, sql_type)
    assert mapped.nullable is optional
    assert set(model.__table__.c.keys()) == set(
        type(
            f"{name}Wide",
            (base,),
            {"__tablename__": f"wide_{name.lower()}", "__module__": __name__},
        ).__table__.c.keys()
    )
