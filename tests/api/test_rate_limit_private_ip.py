"""``RateLimitMiddleware`` says once that every visitor may share a limit (#1255)."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.api import RateLimitMiddleware
from tempest_fastapi_sdk.api.middlewares import _shared_ip
from tempest_fastapi_sdk.api.middlewares._shared_ip import OnceKeys
from tempest_fastapi_sdk.api.middlewares.rate_limit import key_by_ip

HEADER: str = "x-real-ip"


@pytest.fixture(autouse=True)
def fresh_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test the notices of a fresh process.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the state afterwards.
    """
    monkeypatch.setattr(_shared_ip, "_RATE_LIMIT_NOTICES", OnceKeys(limit=2))


def build_client(peer: str = "172.18.0.9", **options: object) -> TestClient:
    """Build a client for a limited app.

    Args:
        peer (str): The transport peer.
        **options (object): Forwarded to :class:`RateLimitMiddleware`.

    Returns:
        TestClient: The client.
    """
    app: FastAPI = FastAPI()

    @app.get("/")
    def root() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(RateLimitMiddleware, max_requests=3, **options)
    return TestClient(app, client=(peer, 5000))


def notices(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return the notices written so far.

    Args:
        caplog (pytest.LogCaptureFixture): The captured log.

    Returns:
        list[str]: One message per notice.
    """
    return [r.getMessage() for r in caplog.records if "rate limit:" in r.getMessage()]


@pytest.mark.parametrize("factory", [False, True])
def test_a_private_ip_in_the_header_warns_once_and_keeps_the_limit(
    caplog: pytest.LogCaptureFixture, factory: bool
) -> None:
    options: dict[str, object] = (
        {"key_func": key_by_ip(trusted_header=HEADER)}
        if factory
        else {"trusted_ip_header": HEADER}
    )
    client = build_client(**options)
    with caplog.at_level(logging.WARNING):
        codes = [
            client.get("/", headers={HEADER: "172.18.0.1"}).status_code
            for _ in range(4)
        ]
    assert codes == [200, 200, 200, 429]
    (message,) = notices(caplog)
    assert "x-real-ip names ip=172.18.0.1" in message


def test_a_health_check_does_not_use_up_the_header_notice(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = build_client(peer="127.0.0.1", trusted_ip_header=HEADER)
    with caplog.at_level(logging.WARNING):
        client.get("/")
        client.get("/")
        client.get("/", headers={HEADER: "172.18.0.1"})
    first, second = notices(caplog)
    assert "without a valid x-real-ip" in first
    assert "x-real-ip names ip=172.18.0.1" in second


@pytest.mark.parametrize(
    ("options", "headers"),
    [
        ({}, {}),
        ({"trusted_ip_header": HEADER}, {HEADER: "8.8.8.8"}),
    ],
)
def test_nothing_is_said_without_a_header_or_for_a_public_ip(
    caplog: pytest.LogCaptureFixture,
    options: dict[str, object],
    headers: dict[str, str],
) -> None:
    client = build_client(**options)
    with caplog.at_level(logging.WARNING):
        assert client.get("/", headers=headers).status_code == 200
    assert notices(caplog) == []
