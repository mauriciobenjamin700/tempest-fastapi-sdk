"""Secret columns never reach ``order_by``.

Security audit (run-2): with no ``orderable_columns`` declared,
``cursor_paginate(order_by="hashed_password")`` was accepted and
``next_cursor`` carried the last row's hash in plain base64 JSON; a forged
cursor turned the same column into a comparison oracle. The text search
already refused ``hashed_password`` and ``__secret_columns__``; the order
path now refuses the same set, whatever ``orderable_columns`` says.
"""

from __future__ import annotations

import base64
import json
from typing import ClassVar

import pytest
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from tempest_fastapi_sdk import BaseModel, BaseRepository
from tempest_fastapi_sdk.exceptions import OrderByNotAllowedException


class SecretAccount(BaseModel):
    __tablename__ = "account_for_order_secret_guard_test"
    __secret_columns__: ClassVar[frozenset[str]] = frozenset({"api_token"})

    email: Mapped[str] = mapped_column(String(64), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(128), nullable=False)
    api_token: Mapped[str] = mapped_column(String(128), nullable=False)


async def _seed(session: AsyncSession) -> None:
    repo = BaseRepository(session, model=SecretAccount)
    await repo.add_all(
        [
            SecretAccount(email="a@x.test", hashed_password="h-a", api_token="t-a"),
            SecretAccount(email="b@x.test", hashed_password="h-b", api_token="t-b"),
        ],
    )


def _decode(cursor: str) -> dict[str, object]:
    padded = cursor + "=" * (-len(cursor) % 4)
    decoded: dict[str, object] = json.loads(base64.urlsafe_b64decode(padded))
    return decoded


class TestSecretColumnsAreNotOrderable:
    @pytest.mark.parametrize("column", ["hashed_password", "api_token"])
    async def test_cursor_paginate_refuses(
        self, session: AsyncSession, column: str
    ) -> None:
        await _seed(session)
        repo = BaseRepository(session, model=SecretAccount)
        with pytest.raises(OrderByNotAllowedException) as exc:
            await repo.cursor_paginate(order_by=column, limit=1)
        assert exc.value.details == {"order_by": column}

    @pytest.mark.parametrize("column", ["hashed_password", "api_token"])
    async def test_paginate_refuses(self, session: AsyncSession, column: str) -> None:
        await _seed(session)
        repo = BaseRepository(session, model=SecretAccount)
        with pytest.raises(OrderByNotAllowedException):
            await repo.paginate(order_by=column)

    async def test_public_column_cursor_carries_no_secret(
        self, session: AsyncSession
    ) -> None:
        await _seed(session)
        repo = BaseRepository(session, model=SecretAccount)
        page = await repo.cursor_paginate(order_by="email", limit=1)
        assert page["next_cursor"] is not None
        payload = _decode(page["next_cursor"])
        assert payload["value"] in {"a@x.test", "b@x.test"}
        assert "h-a" not in json.dumps(payload)
        assert "h-b" not in json.dumps(payload)

    @pytest.mark.parametrize("column", ["hashed_password", "api_token"])
    def test_declaring_a_secret_column_fails_at_construction(
        self, session: AsyncSession, column: str
    ) -> None:
        with pytest.raises(ValueError, match=column):
            BaseRepository(
                session,
                model=SecretAccount,
                orderable_columns={"email", column},
            )
