"""The bucket visibility probe against a real S3 server (#1329).

Opt-in (``make test-docker``). ``test_visibility.py`` runs over a fake that
answers 403 or 200 as told; this measures a MinIO server doing it, with and
without an anonymous-read bucket policy.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator

import httpx
import pytest

from tempest_fastapi_sdk.cli.docker_compose import MINIO_IMAGE
from tempest_fastapi_sdk.storage import (
    AsyncS3Client,
    BucketVisibilityOutcomeEnum,
    verify_bucket_visibility,
)

CONTAINER: str = "tempest-storage-visibility-probe"
PORT: int = 59147

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module")
def endpoint() -> Iterator[str]:
    """Start MinIO in a container and yield its ``host:port``.

    Yields:
        str: The endpoint.
    """
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)
    command = ["docker", "run", "-d", "--rm", "--name", CONTAINER]
    command += ["-p", f"127.0.0.1:{PORT}:9000", MINIO_IMAGE, "server", "/data"]
    started = subprocess.run(command, capture_output=True, text=True)
    if started.returncode != 0:
        pytest.fail(f"could not start {MINIO_IMAGE}: {started.stderr.strip()}")
    try:
        for _ in range(60):
            try:
                url = f"http://127.0.0.1:{PORT}/minio/health/live"
                if httpx.get(url, timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        else:
            pytest.fail("minio never became ready")
        yield f"127.0.0.1:{PORT}"
    finally:
        subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True)


async def test_the_bucket_policy_decides(endpoint: str) -> None:
    """Both buckets are wrong first, then right, and keep no probe object."""
    client = AsyncS3Client(
        endpoint,
        "minioadmin",
        "minioadmin",
        default_bucket="documents",
        public_buckets=["images"],
    )

    def allow_anonymous_reads(bucket: str) -> None:
        statement = {
            "Effect": "Allow",
            "Principal": {"AWS": ["*"]},
            "Action": ["s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{bucket}/*"],
        }
        policy = {"Version": "2012-10-17", "Statement": [statement]}
        client.client.set_bucket_policy(bucket, json.dumps(policy))

    await client.ensure_bucket("documents")
    await client.ensure_bucket("images")
    allow_anonymous_reads("documents")
    wrong = await verify_bucket_visibility(client)
    assert [(r.outcome, r.status_code) for r in wrong] == [
        (BucketVisibilityOutcomeEnum.EXPOSED, 200),
        (BucketVisibilityOutcomeEnum.UNREADABLE, 403),
    ]

    client.client.delete_bucket_policy("documents")
    allow_anonymous_reads("images")
    assert all(report.ok for report in await verify_bucket_visibility(client))

    (missing,) = await verify_bucket_visibility(client, ["absent"])
    assert missing.outcome is BucketVisibilityOutcomeEnum.UNVERIFIED
    assert "NoSuchBucket" in missing.detail
    (unused,) = await verify_bucket_visibility(
        client, ["absent"], optional_buckets=["absent"]
    )
    assert unused.outcome is BucketVisibilityOutcomeEnum.UNUSED
    for bucket in ("documents", "images"):
        assert await client.list_objects(bucket=bucket) == []
