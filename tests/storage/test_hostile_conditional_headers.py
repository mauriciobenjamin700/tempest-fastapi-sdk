"""A forged ``Range`` or ``If-Modified-Since`` is ignored, never a ``500``.

``int`` refuses more than 4300 digits with ``ValueError``, and a date whose
year does not fit is an ``OverflowError``. RFC 9110 asks a server to ignore a
header it cannot read, so both are answered with the whole file.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    make_local_storage_router,
)

CONTENT: bytes = b"0123456789"
"""Body of the object served."""

HOSTILE_HEADERS: list[tuple[str, str]] = [
    ("Range", f"bytes={'9' * 5000}-"),
    ("Range", f"bytes=0-{'9' * 5000}"),
    ("Range", f"bytes=-{'9' * 5000}"),
    ("If-Modified-Since", f"Mon, 01 Jan {'9' * 20} 00:00:00 GMT"),
    ("If-Modified-Since", "Fri, 31 Dec 9999 23:59:59 -2359"),
]
"""Header name and a value the parser used to raise on."""


@pytest.mark.parametrize(
    ("name", "value"),
    HOSTILE_HEADERS,
    ids=["range-start", "range-end", "range-suffix", "year", "offset"],
)
async def test_a_header_that_cannot_be_read_serves_the_file(
    tmp_path: Path, name: str, value: str
) -> None:
    store = LocalObjectStorageClient(
        tmp_path,
        public_url="http://test",
        signing_secret="hostile-headers-secret",
        default_bucket="media",
        route_prefix="/api/storage",
    )
    await store.put_object("v.bin", CONTENT)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(make_local_storage_router(store))
    link = urlsplit(await store.presigned_get_url("v.bin"))

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.get(f"{link.path}?{link.query}", headers={name: value})

    assert response.status_code == 200
    assert response.content == CONTENT
