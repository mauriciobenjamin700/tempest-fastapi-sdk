"""The generated compose's S3 storage, booted for real (#1331).

Opt-in (``make test-docker``). Two registries withdrew the MinIO images, and
the tests on the YAML text kept passing. This one pulls the image, waits for
the healthcheck and reads the bucket the bootstrap container creates.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from tempest_fastapi_sdk.cli.docker_compose import generate
from tempest_fastapi_sdk.storage import AsyncS3Client
from tests.storage.tus.test_restart import free_port

PROJECT: str = "tempest-compose-storage-probe"

pytestmark = [pytest.mark.docker, pytest.mark.timeout(300)]


@pytest.fixture
def endpoint(tmp_path: Path) -> Iterator[str]:
    """Boot the storage services on free ports and yield the S3 address.

    Args:
        tmp_path (Path): Directory of the compose file.

    Yields:
        str: ``host:port`` of the S3 API.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    port = free_port()
    compose = generate(PROJECT, "s3")
    compose = compose.replace("127.0.0.1:9000:", f"127.0.0.1:{port}:")
    compose = compose.replace("127.0.0.1:9001:", f"127.0.0.1:{free_port()}:")
    path = tmp_path / "docker-compose.yaml"
    path.write_text(compose, encoding="utf-8")
    command = ["docker", "compose", "-p", PROJECT, "-f", str(path)]
    try:
        boot = subprocess.run(
            [*command, "up", "--exit-code-from", "minio-bootstrap", "minio-bootstrap"],
            capture_output=True,
            text=True,
        )
        assert boot.returncode == 0, boot.stdout[-2000:] + boot.stderr[-2000:]
        started = subprocess.run(
            [*command, "up", "-d", "--wait", "minio"], capture_output=True, text=True
        )
        assert started.returncode == 0, started.stderr[-2000:]
        yield f"127.0.0.1:{port}"
    finally:
        subprocess.run([*command, "down", "-v"], capture_output=True)


async def test_the_default_bucket_is_ready(endpoint: str) -> None:
    """The bootstrap created ``uploads``, and it takes a write."""
    client = AsyncS3Client(endpoint, "minioadmin", "minioadmin")
    assert await client.bucket_exists("uploads")
    await client.put_object("a.txt", b"hello")
    assert await client.get_object_bytes("a.txt") == b"hello"
