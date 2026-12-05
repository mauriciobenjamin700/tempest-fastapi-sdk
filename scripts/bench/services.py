"""Start the containers a scenario needs, on ports of their own.

Every container is named ``tfs-bench-<service>`` (``tfs-bench-<ns>-<service>``
when ``BENCH_NAMESPACE`` is set, so two runs on one machine do not remove
each other's containers) and removed at the end, so a run never touches a
database or broker that belongs to something else on the machine. Ports are
picked free at start.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import time
from collections.abc import Generator, Iterable

from scripts.bench.http_runner import free_port
from scripts.bench.scenario import ServiceName

IMAGES: dict[ServiceName, str] = {
    "postgres": "postgres:16-alpine",
    "redis": "redis:7-alpine",
    "rabbitmq": "rabbitmq:3-alpine",
}
"""Pinned images, one per service."""

READY_TIMEOUT_S: float = 90.0


def _docker(*args: str, check: bool = True) -> str:
    """Run a docker command and return stdout.

    Args:
        *args (str): Arguments after ``docker``.
        check (bool): Raise on a non-zero exit.

    Returns:
        str: Stripped stdout.
    """
    done = subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=check
    )
    return done.stdout.strip()


def _start(service: ServiceName) -> tuple[str, dict[str, str]]:
    """Start one container and return its name and the env it exposes.

    Args:
        service (ServiceName): Which one.

    Returns:
        tuple[str, dict[str, str]]: Container name and env vars.
    """
    namespace = os.environ.get("BENCH_NAMESPACE", "")
    name = f"tfs-bench-{namespace}-{service}" if namespace else f"tfs-bench-{service}"
    _docker("rm", "-f", name, check=False)
    port = free_port()
    if service == "postgres":
        _docker(
            "run",
            "-d",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:5432",
            "-e",
            "POSTGRES_PASSWORD=bench",
            "-e",
            "POSTGRES_DB=bench",
            IMAGES[service],
            "-c",
            "max_connections=400",
        )
        url = f"postgresql+asyncpg://postgres:bench@127.0.0.1:{port}/bench"
        return name, {"BENCH_POSTGRES_URL": url}
    if service == "redis":
        _docker(
            "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:6379", IMAGES[service]
        )
        return name, {"BENCH_REDIS_URL": f"redis://127.0.0.1:{port}/0"}
    _docker(
        "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:5672", IMAGES[service]
    )
    return name, {"BENCH_RABBITMQ_URL": f"amqp://guest:guest@127.0.0.1:{port}/"}


def _ready(service: ServiceName, name: str) -> bool:
    """Return whether the service inside the container answers.

    RabbitMQ is only probed once its log says the server started: a
    ``rabbitmq-diagnostics`` call that lands before the node wrote its
    Erlang cookie creates the cookie itself, owned by the wrong user, and
    the node then exits with ``Error when reading .erlang.cookie: eacces``.

    Args:
        service (ServiceName): Which one.
        name (str): Container name.

    Returns:
        bool: Ready or not.
    """
    if service == "rabbitmq":
        logs = subprocess.run(["docker", "logs", name], capture_output=True, text=True)
        if "Server startup complete" not in logs.stdout + logs.stderr:
            return False
    probes: dict[ServiceName, list[str]] = {
        "postgres": ["pg_isready", "-U", "postgres", "-d", "bench", "-h", "127.0.0.1"],
        "redis": ["redis-cli", "ping"],
        "rabbitmq": ["rabbitmq-diagnostics", "-q", "check_port_connectivity"],
    }
    done = subprocess.run(
        ["docker", "exec", name, *probes[service]], capture_output=True, text=True
    )
    return done.returncode == 0


@contextlib.contextmanager
def services(needed: Iterable[ServiceName]) -> Generator[dict[str, str]]:
    """Start ``needed`` containers, yield their env, remove them after.

    Args:
        needed (Iterable[ServiceName]): Services to start.

    Yields:
        dict[str, str]: ``BENCH_*_URL`` variables.

    Raises:
        RuntimeError: When a container does not become ready in time.
    """
    started: list[str] = []
    env: dict[str, str] = {}
    try:
        for service in dict.fromkeys(needed):
            name, exposed = _start(service)
            started.append(name)
            env.update(exposed)
            deadline = time.monotonic() + READY_TIMEOUT_S
            while not _ready(service, name):
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{name} not ready after {READY_TIMEOUT_S}s")
                time.sleep(1)
            if service == "postgres":
                time.sleep(2)
        yield env
    finally:
        for name in started:
            _docker("rm", "-f", name, check=False)


__all__: list[str] = ["IMAGES", "services"]
