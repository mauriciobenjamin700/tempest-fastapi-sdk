"""``StorageSettings.is_private_endpoint`` classification."""

from __future__ import annotations

import pytest

from tempest_fastapi_sdk.settings import StorageSettings


@pytest.mark.parametrize(
    "endpoint",
    [
        "bucket:9000",
        "localhost:9000",
        "10.0.0.5:9000",
        "192.168.1.10",
        "http://172.16.0.2:9000/path",
        "[fd00::1]:9000",
        "[::1]:9000",
    ],
)
def test_private_endpoints(endpoint: str) -> None:
    assert StorageSettings.is_private_endpoint(endpoint) is True


@pytest.mark.parametrize(
    "endpoint",
    ["s3.amazonaws.com", "8.8.8.8:9000", "https://minio.acme.io:9000"],
)
def test_public_endpoints(endpoint: str) -> None:
    assert StorageSettings.is_private_endpoint(endpoint) is False


@pytest.mark.parametrize(
    "endpoint",
    ["10.1:9000", "127.1:9000", "0x7f.1", "167772161:9000", "[::ffff:10.0.0.1]:9000"],
)
def test_ipv4_shorthand_and_mapped_forms_are_private(endpoint: str) -> None:
    """``getaddrinfo`` reads these as RFC 1918 / loopback addresses (#991)."""
    assert StorageSettings.is_private_endpoint(endpoint) is True
