"""A PostgreSQL server for the tests SQLite cannot answer.

SQLite serializes writers and ignores ``FOR UPDATE``, so a claim about two
transactions racing for one row is only proven on a real server. Tests that
make such a claim carry ``@pytest.mark.docker`` and read their URL here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

POSTGRES_IMAGE: str = "postgres:16-alpine"
"""Image started when ``TEST_POSTGRES_URL`` is not set."""


@contextmanager
def postgres_server(name: str, port: int) -> Iterator[str]:
    """Yield an async URL: ``TEST_POSTGRES_URL``, or a throwaway container.

    Args:
        name (str): Container name, unique per test module so two modules
            running in parallel never share one.
        port (int): Loopback port to publish, unique for the same reason.

    Yields:
        str: A ``postgresql+asyncpg://`` URL.
    """
    configured = os.environ.get("TEST_POSTGRES_URL")
    if configured:
        yield configured
        return
    if shutil.which("docker") is None:
        pytest.skip("docker CLI not installed")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        pytest.skip("docker daemon not reachable")
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    started = subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-e",
            "POSTGRES_PASSWORD=probe",
            "-e",
            "POSTGRES_DB=probe",
            "-p",
            f"127.0.0.1:{port}:5432",
            POSTGRES_IMAGE,
        ],
        capture_output=True,
        text=True,
    )
    if started.returncode != 0:
        pytest.skip(f"could not start {POSTGRES_IMAGE}: {started.stderr.strip()}")
    try:
        for _ in range(60):
            ready = subprocess.run(
                ["docker", "exec", name, "pg_isready", "-U", "postgres"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        else:
            pytest.skip("postgres never became ready")
        time.sleep(1)
        yield f"postgresql+asyncpg://postgres:probe@127.0.0.1:{port}/probe"
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
