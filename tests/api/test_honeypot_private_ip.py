"""A private client IP is refused by the honeypot, never banned (#1255).

An inner proxy that names itself in ``X-Real-IP`` gives every visitor the same
private address. The first scanner probe then banned that address, and with it
everyone, for 24 hours.
"""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tempest_fastapi_sdk.api import HoneypotBanMiddleware, MemoryBanStore
from tempest_fastapi_sdk.api.middlewares import _shared_ip, honeypot
from tempest_fastapi_sdk.api.middlewares._shared_ip import OnceKeys, is_shared_ip

HEADER: str = "x-real-ip"

LOGGER: str = "tempest_fastapi_sdk.api.middlewares.honeypot"

PROBE: str = "/.git/config"

SHARED: list[str] = [
    "10.0.0.7",
    "172.16.0.1",
    "172.18.0.1",
    "172.31.255.254",
    "192.168.1.1",
    "127.0.0.1",
    "169.254.10.1",
    "100.64.0.1",
    "::1",
    "fc00::1",
    "fd12:3456::1",
    "fe80::1",
    "::ffff:172.18.0.1",
]

PUBLIC: list[str] = [
    "8.8.8.8",
    "172.32.0.1",
    "100.128.0.1",
    "203.0.113.9",
    "2001:4860:4860::8888",
    "::ffff:8.8.8.8",
]


@pytest.fixture(autouse=True)
def fresh_notices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test the notices of a fresh process.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the state afterwards.
    """
    monkeypatch.setattr(honeypot, "_SHARED_IP_NOTICES", OnceKeys(limit=100))


def build_client(store: MemoryBanStore, **options: object) -> TestClient:
    """Build a client for a guarded app with one honest route.

    Args:
        store (MemoryBanStore): Where bans are kept.
        **options (object): Forwarded to :class:`HoneypotBanMiddleware`.

    Returns:
        TestClient: The client.
    """
    app: FastAPI = FastAPI()

    @app.get("/api/me")
    def me() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(
        HoneypotBanMiddleware,
        store=store,
        **{"trusted_ip_header": HEADER, **options},
    )
    return TestClient(app)


def status(client: TestClient, path: str, ip: str) -> int:
    """Request ``path`` as the client the proxy names.

    Args:
        client (TestClient): The client.
        path (str): The path.
        ip (str): What the proxy claims.

    Returns:
        int: The status code.
    """
    return client.get(path, headers={HEADER: ip}).status_code


class TestWhatIsBanned:
    @pytest.mark.parametrize("ip", SHARED)
    def test_a_shared_ip_is_refused_and_not_banned(self, ip: str) -> None:
        store = MemoryBanStore()
        client = build_client(store)
        assert status(client, PROBE, ip) == 403
        assert store._bans == {}
        assert status(client, "/api/me", ip) == 200

    @pytest.mark.parametrize("ip", PUBLIC)
    def test_a_public_ip_is_banned_as_before(self, ip: str) -> None:
        client = build_client(MemoryBanStore())
        assert status(client, PROBE, ip) == 403
        assert status(client, "/api/me", ip) == 403

    @pytest.mark.parametrize("ip", SHARED)
    async def test_a_ban_written_by_an_older_version_is_ignored(self, ip: str) -> None:
        store = MemoryBanStore()
        await store.ban(ip, ttl_seconds=60, reason=PROBE)
        assert status(build_client(store), "/api/me", ip) == 200
        assert await store.is_banned(ip)

    @pytest.mark.parametrize("ip", SHARED)
    def test_the_option_restores_the_ban(self, ip: str) -> None:
        client = build_client(MemoryBanStore(), ban_private_ips=True)
        assert status(client, PROBE, ip) == 403
        assert status(client, "/api/me", ip) == 403

    def test_the_transport_peer_follows_the_same_rule(self) -> None:
        store = MemoryBanStore()
        app = build_client(store, trusted_ip_header=None).app
        peer = TestClient(app, client=("172.18.0.1", 5000))
        assert peer.get(PROBE).status_code == 403
        assert store._bans == {}

    def test_only_an_address_can_be_shared(self) -> None:
        assert not is_shared_ip("testclient")
        assert not is_shared_ip("")
        assert is_shared_ip("fe80::1%eth0")


class TestTheLog:
    def test_the_error_names_ip_target_and_header_once(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = build_client(MemoryBanStore())
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            for _ in range(3):
                assert status(client, "/api/.git/config", "172.18.0.1") == 403
            assert status(client, PROBE, "10.0.0.7") == 403

        errors = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(errors) == 2
        message = errors[0].getMessage()
        for part in ("172.18.0.1", "/api/.git/config", "trusted_ip_header=x-real-ip"):
            assert part in message
        assert errors[0].ban_seconds == 0
        assert len(caplog.records) == 4
        assert "refused non-public" in caplog.records[1].getMessage()

    def test_the_number_of_errors_is_bounded(
        self, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        notices = OnceKeys(limit=3)
        monkeypatch.setattr(honeypot, "_SHARED_IP_NOTICES", notices)
        client = build_client(MemoryBanStore())
        with caplog.at_level(logging.ERROR, logger=LOGGER):
            for last in range(10):
                assert status(client, PROBE, f"10.0.0.{last}") == 403
        assert len(caplog.records) == 3
        assert len(notices._seen) == 3

    @pytest.mark.parametrize("ip", ["172.18.0.1", "8.8.8.8"])
    def test_the_target_is_escaped_and_redacted(
        self, caplog: pytest.LogCaptureFixture, ip: str
    ) -> None:
        client = build_client(MemoryBanStore())
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            path = "/.git/config%0AERROR%20forged?ticket=hunter2"
            assert status(client, path, ip) == 403
        record = caplog.records[0]
        for text in (record.getMessage(), record.http_target):
            assert "\n" not in text
            assert "\\nERROR forged" in text
            assert "hunter2" not in text

    def test_the_option_silences_the_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        client = build_client(MemoryBanStore(), ban_private_ips=True)
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert status(client, PROBE, "172.18.0.1") == 403
        assert [r.levelno for r in caplog.records] == [logging.WARNING]


def test_the_notices_have_a_ceiling() -> None:
    assert _shared_ip._RATE_LIMIT_NOTICES.limit == 2
