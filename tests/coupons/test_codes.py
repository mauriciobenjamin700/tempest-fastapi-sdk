"""One code, however it was typed, pasted or generated."""

from __future__ import annotations

import sys
import unicodedata
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

from tempest_fastapi_sdk import AsyncDatabaseManager, register_exception_handlers
from tempest_fastapi_sdk.coupons import make_coupons_router, normalize_coupon_code
from tests.coupons._app import add_coupon, add_users, service_for

DECOMPOSED: str = unicodedata.normalize("NFD", "promoção")
"""The same word with the accents as separate characters."""


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        (" ten ", "TEN"),
        ("promoção", "PROMOÇÃO"),
        (DECOMPOSED, "PROMOÇÃO"),
        ("promo\N{ZERO WIDTH SPACE}10\N{ZERO WIDTH SPACE}", "PROMO10"),
        ("\N{ZERO WIDTH NO-BREAK SPACE}ten", "TEN"),
        ("ten\N{NO-BREAK SPACE}", "TEN"),
        ("\N{MATHEMATICAL BOLD CAPITAL T}EN", "TEN"),
        ("\N{FULLWIDTH LATIN CAPITAL LETTER T}EN", "TEN"),
        ("te\x00n", "TEN"),
        ("ten\ud800", "TEN"),
        ("\N{ZERO WIDTH SPACE}", ""),
        ("\N{GREEK CAPITAL LETTER TAU}EN", "\N{GREEK CAPITAL LETTER TAU}EN"),
    ],
)
def test_the_stored_form(typed: str, stored: str) -> None:
    """Look-alikes of the same character meet; a Greek tau stays Greek."""
    assert normalize_coupon_code(typed) == stored


def test_normalizing_twice_changes_nothing() -> None:
    """Otherwise a stored code would not be found by its own text."""
    unstable = [
        character
        for character in map(chr, range(sys.maxunicode + 1))
        if normalize_coupon_code(normalize_coupon_code(character))
        != normalize_coupon_code(character)
    ]
    assert unstable == []


def test_a_code_of_loose_accents_costs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The code comes from the buyer, and nothing bounds it before this.

    ``unicodedata.normalize`` is quadratic in a run of combining marks on
    CPython 3.12 and 3.13, so 64 KB of them held the event loop for a second.
    """
    received: list[int] = []
    real = unicodedata.normalize

    def spy(form: Any, text: str) -> str:
        received.append(len(text))
        return real(form, text)

    monkeypatch.setattr(unicodedata, "normalize", spy)
    normalize_coupon_code("a" + "\u0301" * 16_000 + "\u0327" * 16_000)
    assert received
    assert max(received) < 100


@pytest.mark.parametrize("typed", [DECOMPOSED, "promoção\N{ZERO WIDTH SPACE}"])
async def test_the_code_is_found_and_is_unique(
    db: AsyncDatabaseManager, typed: str
) -> None:
    """Two spellings of one code are one coupon, with one limit."""
    (user_id,) = await add_users(db)
    await add_coupon(db, code="PROMOÇÃO")

    async with db.get_session_context() as session:
        quote = await service_for(session).evaluate(
            typed, user_id=user_id, amount_cents=5000
        )
    assert (quote.code, quote.rejection) == ("PROMOÇÃO", None)
    with pytest.raises(IntegrityError):
        await add_coupon(db, code=typed)


@pytest.mark.parametrize(
    ("body", "status", "rejection"),
    [
        ({"code": "ten", "amount_cents": 5000}, 200, None),
        ({"code": "nope\x00", "amount_cents": 5000}, 200, "NOT_FOUND"),
        ({"code": "\x00", "amount_cents": 5000}, 200, "NOT_FOUND"),
        ({"code": "ten", "amount_cents": 5000, "currency": "R$1"}, 422, None),
    ],
)
async def test_the_quote_route_never_answers_500(
    db: AsyncDatabaseManager, body: dict[str, object], status: int, rejection: str
) -> None:
    """PostgreSQL has no NUL in text, so the code cannot reach it with one."""
    (user_id,) = await add_users(db)
    await add_coupon(db)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(
        make_coupons_router(
            service_factory=service_for,
            session_factory=db.session_dependency,
            current_user_id=lambda: user_id,
        )
    )
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/api/coupons/quote", json=body)

    assert response.status_code == status
    if status == 200:
        assert response.json()["rejection"] == rejection
