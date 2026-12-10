"""The list export: formula neutralization, numbers, and the row cap.

Covers issue #1050. A cell that Excel would open as a formula is written as
text even when the formula starts after a ``;`` (Excel in pt-BR and de-DE
splits a ``.csv`` on ``;``), a negative ``Decimal`` keeps its sign like a
float does, ``export_max_rows`` below 1 is refused at construction, and a
capped export says so in its headers.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass
from decimal import Decimal

import pytest

from tempest_fastapi_sdk import AsyncDatabaseManager
from tempest_fastapi_sdk.admin import AdminSite, UserModelAuthBackend, make_admin_router
from tempest_fastapi_sdk.admin.router import _to_csv
from tests.admin import wave2_world as wave2

_TRIGGERS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
"""The OWASP formula triggers the export neutralizes."""


@dataclass
class _Row:
    """A stand-in for an ORM row: the export only reads attributes."""

    label: object
    n: object


def _cells_as_semicolon_excel(text: str) -> list[str]:
    """Split a CSV the way Excel does when its list separator is ``;``.

    ``csv.reader`` with ``delimiter=";"`` honours a ``"`` only at the start
    of a field and ends a record at a line break outside one, which is the
    behaviour the issue describes for Excel in those locales.

    Args:
        text (str): The CSV document.

    Returns:
        list[str]: Every cell of every record.
    """
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=";")
    return [cell for record in reader for cell in record]


class TestFormulaAfterSemicolon:
    @pytest.mark.parametrize(
        "value",
        [
            "x;=cmd|' /C calc'!A0;",
            "x;\"=cmd|' /C calc'!A0",
            "x;+1+1",
            "x;-1+1",
            "x;@SUM(A1)",
            "a\n=1+1",
            "a\r\n@SUM(A1)",
        ],
    )
    def test_no_semicolon_cell_starts_with_a_trigger(self, value: str) -> None:
        text = _to_csv(["label", "n"], [_Row(label="lead", n=value)])
        cells = _cells_as_semicolon_excel(text)
        assert not [cell for cell in cells if cell.startswith(_TRIGGERS)], cells

    def test_issue_payload_is_written_with_the_quote(self) -> None:
        text = _to_csv(["label", "n"], [_Row(label="x;=cmd|' /C calc'!A0;", n=1)])
        assert text == "label,n\r\nx;'=cmd|' /C calc'!A0;,1\r\n"

    def test_comma_reader_still_sees_one_cell(self) -> None:
        text = _to_csv(["label", "n"], [_Row(label="x;=1", n=1)])
        rows = list(csv.DictReader(io.StringIO(text)))
        assert rows == [{"label": "x;'=1", "n": "1"}]

    def test_plain_semicolons_are_untouched(self) -> None:
        text = _to_csv(["label", "n"], [_Row(label="a;b;c", n=1)])
        assert text == "label,n\r\na;b;c,1\r\n"


class TestNumbers:
    def test_negative_decimal_keeps_its_sign_like_a_float(self) -> None:
        text = _to_csv(["label", "n"], [_Row(label=Decimal("-7.25"), n=-7.25)])
        assert text == "label,n\r\n-7.25,-7.25\r\n"

    def test_non_finite_decimal_is_still_neutralized(self) -> None:
        text = _to_csv(["label", "n"], [_Row(label=Decimal("-Infinity"), n=1)])
        assert text == "label,n\r\n'-Infinity,1\r\n"


class TestExportMaxRows:
    @pytest.mark.parametrize("cap", [0, -1])
    def test_below_one_is_refused_at_construction(self, cap: int) -> None:
        with pytest.raises(ValueError, match="export_max_rows"):
            make_admin_router(
                AdminSite(title="x"),
                db=AsyncDatabaseManager("sqlite+aiosqlite:///:memory:"),
                auth_backend=UserModelAuthBackend(wave2.W2User),
                secret_key=wave2.SECRET,
                export_max_rows=cap,
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("fmt", ["csv", "json"])
    async def test_truncated_export_says_so(
        self, fmt: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        db = await wave2.new_database()
        try:
            async for world in wave2.open_world(db, scoped=False, export_max_rows=1):
                with caplog.at_level(
                    logging.WARNING, logger="tempest_fastapi_sdk.admin.router"
                ):
                    resp = await world.client.get(f"{wave2.ARTICLES}/export.{fmt}")
        finally:
            await db.drop_tables()
            await db.disconnect()
        assert resp.status_code == 200
        assert resp.headers["x-export-truncated"] == "true"
        assert resp.headers["x-total-count"] == "2"
        assert "truncated: 1 of 2 rows" in caplog.text

    @pytest.mark.asyncio
    async def test_complete_export_has_no_truncation_header(self) -> None:
        db = await wave2.new_database()
        try:
            async for world in wave2.open_world(db, scoped=False):
                resp = await world.client.get(f"{wave2.ARTICLES}/export.csv")
        finally:
            await db.drop_tables()
            await db.disconnect()
        assert resp.status_code == 200
        assert "x-export-truncated" not in resp.headers
        assert "x-total-count" not in resp.headers
