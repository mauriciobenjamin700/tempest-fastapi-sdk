"""Tables shared by the legal document tests."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Integer
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import AsyncDatabaseManager, BaseModel
from tempest_fastapi_sdk.db import BaseUserModel
from tempest_fastapi_sdk.legal import make_legal_acceptance_model


class LegalUser(BaseUserModel):
    """UUID-keyed user."""

    __tablename__ = "legal_users"


class LegalIntUser(BaseModel):
    """Integer-keyed user."""

    __tablename__ = "legal_int_users"

    id: Mapped[int] = mapped_column(  # type: ignore[assignment]
        Integer, primary_key=True, autoincrement=True
    )


Acceptance = make_legal_acceptance_model(
    user_table="legal_users", tablename="t_acceptances", class_name="Acceptance"
)
IntAcceptance = make_legal_acceptance_model(
    user_table="legal_int_users",
    tablename="t_int_acceptances",
    class_name="IntAcceptance",
    user_id_type=int,
)

TABLES: list[Any] = [
    model.__table__ for model in (LegalUser, LegalIntUser, Acceptance, IntAcceptance)
]
"""Every table above, parents first."""


async def add_user(db: AsyncDatabaseManager) -> Any:
    """Create a UUID-keyed user.

    Args:
        db (AsyncDatabaseManager): The test database.

    Returns:
        Any: The id.
    """
    async with db.get_session_context() as session:
        user = LegalUser(email="ana@example.com", hashed_password="x")
        session.add(user)
        await session.flush()
        return user.id
