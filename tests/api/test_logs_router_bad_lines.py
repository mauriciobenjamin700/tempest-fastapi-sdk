"""One bad line in a log file no longer fails ``GET /logs`` (#1028).

Each case writes a well-formed record plus one problematic line to
``info.log``. Before the fix every one of them answered ``500`` for the
whole page: a record without ``logger`` or with a numeric ``level`` failed
``LogEntrySchema`` when the page was built, a timestamp without an offset
made the ``start`` comparison raise ``TypeError``, and a byte that is not
UTF-8 raised ``UnicodeDecodeError`` while reading the file.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk.api import make_logs_router, read_log_entries

GOOD: dict[str, str] = {
    "timestamp": "2026-01-01T00:00:00.000Z",
    "level": "INFO",
    "logger": "test",
    "message": "good",
}


def _write(tmp_path: Path, bad: bytes) -> None:
    """Write one valid record followed by ``bad`` to ``info.log``.

    Args:
        tmp_path (Path): The log directory.
        bad (bytes): The problematic line, newline included.
    """
    (tmp_path / "info.log").write_bytes((json.dumps(GOOD) + "\n").encode() + bad)


def _line(record: dict[str, Any]) -> bytes:
    """Encode ``record`` as one JSON log line.

    Args:
        record (dict[str, Any]): The record to encode.

    Returns:
        bytes: The UTF-8 JSON line, newline included.
    """
    return (json.dumps(record) + "\n").encode()


async def _get(tmp_path: Path, params: dict[str, str]) -> tuple[int, Any]:
    """Call ``GET /logs`` on a router over ``tmp_path``.

    Args:
        tmp_path (Path): The log directory.
        params (dict[str, str]): Query parameters.

    Returns:
        tuple[int, Any]: The status code and the decoded body.
    """
    app = FastAPI()
    app.include_router(make_logs_router(log_dir=tmp_path, allow_unauthenticated=True))
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/logs", params=params)
    return (
        response.status_code,
        response.json() if response.status_code == 200 else None,
    )


class TestInvalidRecordIsSkipped:
    """A record that does not fit ``LogEntrySchema`` is left out of the page."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad",
        [
            {"timestamp": "2026-01-01T00:00:01.000Z", "level": "INFO", "message": "x"},
            {**GOOD, "timestamp": "2026-01-01T00:00:01.000Z", "level": 20},
            {**GOOD, "timestamp": "2026-01-01T00:00:01.000Z", "message": None},
            ["not", "an", "object"],
        ],
        ids=["missing-logger", "numeric-level", "null-message", "json-array"],
    )
    async def test_page_answers_with_the_valid_records(
        self, tmp_path: Path, bad: object
    ) -> None:
        _write(tmp_path, (json.dumps(bad) + "\n").encode())
        status, body = await _get(tmp_path, {})
        assert status == 200
        assert body["total"] == 1
        assert [item["message"] for item in body["items"]] == ["good"]

    @pytest.mark.asyncio
    async def test_skipped_lines_are_logged_once_per_request(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        bad = {"timestamp": "2026-01-01T00:00:01.000Z", "level": "INFO"}
        _write(tmp_path, _line(bad) + _line(bad) + b"not json\n")
        with caplog.at_level(logging.WARNING, logger="tempest_fastapi_sdk"):
            status, _ = await _get(tmp_path, {})
        assert status == 200
        warnings = [r for r in caplog.records if "not valid log records" in r.message]
        assert len(warnings) == 1
        assert "3 line(s)" in warnings[0].getMessage()

    def test_read_log_entries_reports_the_count(self, tmp_path: Path) -> None:
        _write(tmp_path, _line({"level": "INFO"}) + b"{broken\n")
        result = read_log_entries(tmp_path, "info")
        assert [entry["message"] for entry in result.entries] == ["good"]
        assert result.skipped == 2

    def test_a_clean_file_skips_nothing(self, tmp_path: Path) -> None:
        _write(tmp_path, _line({**GOOD, "message": "second"}))
        assert read_log_entries(tmp_path, "info").skipped == 0


class TestNaiveRecordTimestamp:
    """A record timestamp without an offset is read as UTC."""

    @pytest.mark.asyncio
    async def test_start_bound_does_not_fail_the_page(self, tmp_path: Path) -> None:
        _write(tmp_path, _line({**GOOD, "timestamp": "2026-01-01T00:00:01"}))
        status, body = await _get(tmp_path, {"start": "2025-12-31T00:00:00Z"})
        assert status == 200
        assert body["total"] == 2

    @pytest.mark.asyncio
    async def test_it_is_compared_as_utc(self, tmp_path: Path) -> None:
        naive = {**GOOD, "timestamp": "2026-01-01T03:00:00", "message": "naive"}
        _write(tmp_path, _line(naive))
        status, body = await _get(tmp_path, {"start": "2026-01-01T02:30:00+00:00"})
        assert status == 200
        assert [item["message"] for item in body["items"]] == ["naive"]
        status, body = await _get(tmp_path, {"start": "2026-01-01T03:30:00+00:00"})
        assert status == 200
        assert body["total"] == 0


class TestUndecodableBytes:
    """A byte that is not UTF-8 is replaced, not fatal."""

    @pytest.mark.asyncio
    async def test_the_record_is_served_with_a_replacement_character(
        self, tmp_path: Path
    ) -> None:
        bad = (
            b'{"timestamp": "2026-01-01T00:00:01.000Z", "level": "INFO", '
            b'"logger": "test", "message": "caf\xe9"}\n'
        )
        _write(tmp_path, bad)
        status, body = await _get(tmp_path, {})
        assert status == 200
        assert [item["message"] for item in body["items"]] == ["caf�", "good"]

    @pytest.mark.asyncio
    async def test_a_byte_that_breaks_the_json_skips_only_that_line(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path, b"\xff\xfe\n")
        status, body = await _get(tmp_path, {})
        assert status == 200
        assert body["total"] == 1
