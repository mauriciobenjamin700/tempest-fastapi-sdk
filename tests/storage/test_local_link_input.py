"""Hostile link input on ``LocalObjectStorageClient`` (#1008)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk import register_exception_handlers
from tempest_fastapi_sdk.storage import (
    LocalObjectStorageClient,
    make_local_storage_router,
)


@pytest.mark.parametrize("digits", [4300, 4301, 5000])
def test_oversized_expires_is_an_invalid_link(tmp_path: Path, digits: int) -> None:
    """An ``expires`` past Python's int-conversion limit answers ``403``.

    The guard ``isdigit()`` let it through and ``int()`` raised
    ``ValueError: Exceeds the limit (4300 digits)``, which answered ``500``.

    Args:
        tmp_path (Path): The store's root.
        digits (int): Length of the all-nines ``expires``.
    """
    store = LocalObjectStorageClient(
        tmp_path,
        public_url="http://testserver",
        signing_secret="test-local-link-input-secret",
        default_bucket="uploads",
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(make_local_storage_router(store))
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get(
        f"{store.route_prefix}/uploads/a.txt",
        params={"expires": "9" * digits, "signature": "x"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "SIGNED_URL_INVALID"


@pytest.mark.parametrize("prefix", ["/", "//"])
def test_root_route_prefix_names_the_real_problem(
    tmp_path: Path,
    prefix: str,
) -> None:
    """``route_prefix="/"`` starts with ``/``; the error says it is the root.

    Args:
        tmp_path (Path): The store's root.
        prefix (str): A prefix that strips to the empty path.
    """
    with pytest.raises(ValueError, match="cannot be the root path") as raised:
        LocalObjectStorageClient(
            tmp_path,
            public_url="http://testserver",
            signing_secret="test-local-link-input-secret",
            route_prefix=prefix,
        )
    assert "must start with" not in str(raised.value)


def test_relative_route_prefix_is_still_refused(tmp_path: Path) -> None:
    """A prefix without the leading ``/`` keeps its own message.

    Args:
        tmp_path (Path): The store's root.
    """
    with pytest.raises(ValueError, match="must start with '/'"):
        LocalObjectStorageClient(
            tmp_path,
            public_url="http://testserver",
            signing_secret="test-local-link-input-secret",
            route_prefix="storage",
        )
